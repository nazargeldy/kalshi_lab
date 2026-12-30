"""
Kalshi paper-trading account + dashboard.

Funded with $1,000. It opens a small simulated position on every alert and
settles when the real market settles.

Design decisions carried over from the previous project's failures:
  - CASH ACCOUNTING: money leaves cash when a bet opens, so exposure can never
    exceed the account (the old one showed $7,666 deployed on a $1,534 account).
  - PER-EVENT CAP: no single event can take more than EVENT_CAP_PCT of the
    account (one FOMC event across 25 correlated sub-markets cost -52%).
  - FORWARD-ONLY: starts at inception, never replays history as if we had traded it.
  - SIGNAL WIN RATE reported alongside account return, so a cash-constrained
    account can't flatter the underlying strategy (or vice versa).
  - Fees modelled with Kalshi's real formula.
  - BRAKES (2026-12-24): small flat bets, half the account always kept out of
    the market, a cap on bets that win and lose together, and a stop.
  - TWO SOURCES (2026-12-25): the alerts, and the earnings-call desk (calls.py).
    Same account and same brakes, but each is measured on its own.

Run:
  python src/paper_trader.py --report
  python src/paper_trader.py --html docs/index.html
"""
import argparse
import math
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "kalshi_alerts.db")


def load_accounts():
    """Accounts are independent paper simulations over the SAME shared alert
    stream. Each has its own bankroll, cash, positions and caps, so one account
    can never influence another."""
    import json
    cfg = os.path.join(ROOT, "accounts.json")
    if not os.path.exists(cfg):
        return [{"id": "main", "label": "Main", "paper_bankroll_cents": 100000}]
    with open(cfg, encoding="utf-8") as f:
        return [a for a in json.load(f).get("accounts", []) if a.get("enabled", True)]


STARTING_CENTS = 1000_00              # $1,000 default
EVENT_CAP_PCT = 0.15                  # max 15% of account on any one event
MAX_STAKE_CENTS = 40_00
MIN_STAKE_CENTS = 20_00
APPLY_FEES = True

# FLAT sizing - the same fraction of the account on every alert, whatever the
# score says.
#
# This used to scale with score ("if confidence is highest, invest more"). That
# was backwards. Measured over the 292 settled alerts, the score is
# ANTI-predictive:
#     Spearman rho(score, per-trade ROI) = -0.100   (permutation p = 0.08)
#     score  <80   n=132   ROI  -0.9%   <- best band
#     score >=85   n= 94   ROI -16.5%   <- worst band
# So the old ladder put 5% of the account on the bets most likely to lose and
# 2% on the ones most likely to win. Flat sizing removes that leak. It is the
# honest default until a scoring model exists that demonstrably ranks outcomes;
# restoring a ladder requires rho > 0 with a CI that excludes zero.
FLAT_STAKE_PCT = 0.025
SIZING = [(0, FLAT_STAKE_PCT)]

# 2026-11-17: stake raised to 5% of the account, near the Kelly fraction (~5.5%)
# for the measured +5.1%/trade edge; a 6-week Monte Carlo on the 88 settled
# trades gave the best median there (+27%, vs +19% at 2.5%). Keyed on alert
# time so every alert before the cutoff replays exactly as it was traded and
# the existing record is never rewritten. No absolute cap after the cutoff;
# EVENT_CAP_PCT still bounds any one event.
STAKE_CHANGE_TS = "2026-11-17T02:45:00+00:00"
NEW_STAKE_PCT = 0.05

# 2026-12-24: that raise was a mistake. The +5.1% edge it was sized for was luck
# on 88 trades. Replaying the same alerts with the old stake ends at $773, with
# the 5% stake at $515, so the raise itself cost about half of the loss, and
# nothing stopped the account from sitting 98% in open bets. From RISK_TS on:
#   - 1% of the account per bet
#   - never more than half the account in open bets
#   - never more than 5% on bets that win and lose together (rules.FAMILIES)
#   - once these bets are down 15% of the account from their best point, betting
#     stops and stays stopped until a person changes something. Alerts go on.
# Small on purpose: replayed over a year, these alerts break even (n=1,513, +0.3%
# per bet, CI [-6%, +7%]) and no market type is reliably better than another.
# Raise nothing until "won" stays above "needed" over a few hundred settled bets.
# Everything before RISK_TS keeps the decisions and results it already had; the
# bets open at that moment settle normally.
RISK_TS = "2026-12-24T18:20:00+00:00"
RISK_STAKE_PCT = 0.01
MAX_DEPLOYED_PCT = 0.50
FAMILY_CAP_PCT = 0.05
STOP_LOSS_PCT = 0.15

# 2026-12-30: the alerts get no more paper money. Replayed over a year at the price really
# asked a minute later, even the best kind found (the big order and the alert on the same
# side, 4-30 days to go) made +2% a bet, CI [-13%, +16%], and the rest lost. So the account
# bets only on what made money in every period it was tested on: the earnings-call desk.
# Alerts are still sent and still measured, so a change for the better would show.
# Bets already open settle normally, and nothing before this moment changes.
WATCH_TS = "2026-12-30T02:40:00+00:00"
WATCH_WHY = "only watching: over a year, alerts alone made nothing after costs"


def fee_cents(contracts, price_cents):
    if not APPLY_FEES:
        return 0
    p = price_cents / 100.0
    return math.ceil(0.07 * contracts * p * (1 - p) * 100)


def stake_pct(score):
    for thr, pct in SIZING:
        if score >= thr:
            return pct
    return SIZING[-1][1]


def fmt(c):
    return "${:,.2f}".format(c / 100.0)


def measure(settled):
    """Did these alerts win more often than their prices needed them to?
    settled: [(entry_cents, won)]. `needed` is the win rate that only just pays
    back the price plus Kalshi's fee."""
    n = len(settled)
    if not n:
        return {"n": 0, "wins": 0, "won": 0.0, "needed": 0.0, "roi": 0.0}
    prices = [(e / 100.0, w) for e, w in settled]
    return {"n": n, "wins": sum(1 for _, w in prices if w),
            "won": sum(1 for _, w in prices if w) / n,
            "needed": sum(p + 0.07 * p * (1 - p) for p, _ in prices) / n,
            "roi": sum((1 / p if w else 0) - 1 - 0.07 * (1 - p) for p, w in prices) / n}


def load_call_bets(con):
    """Bets of the earnings-call desk. Their size and price come from calls.py, and
    a resting order pays no fee in these series."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='call_bets'").fetchone():
        return []
    return [{"id": "call{}".format(i), "ts": ts, "ticker": tk, "event": ev,
             "title": "{} call: “{}”".format(company, word), "side": side, "entry": price,
             "score": None, "stake": round(stake), "contracts": n, "fee": 0, "link": None,
             "result": result if result in ("WIN", "LOSS") else None, "settled_ts": settled_ts}
            for i, ts, tk, ev, company, word, side, price, n, stake, result, settled_ts in con.execute(
                "SELECT id, ts, ticker, event_ticker, company, word, side, no_cents, contracts, "
                "stake_cents, result, settled_ts FROM call_bets")]


def measure_calls(bets):
    """measure() for the call desk: one word is one bet, however many buyers it took to
    fill it, and the result is per dollar used because some orders fill only in part."""
    words = {}
    for b in bets:
        if b["result"]:
            w = words.setdefault(b["ticker"], {"cost": 0, "n": 0.0, "won": b["result"] == "WIN"})
            w["cost"] += b["stake"]
            w["n"] += b["contracts"]
    n, used = len(words), sum(w["cost"] for w in words.values())
    if not used:
        return {"n": 0, "wins": 0, "won": 0.0, "needed": 0.0, "roi": 0.0, "used": 0}
    wins = [w for w in words.values() if w["won"]]
    return {"n": n, "wins": len(wins), "won": len(wins) / n,
            "needed": sum(w["cost"] / w["n"] for w in words.values()) / n / 100.0,
            "roi": sum(100 * w["n"] for w in wins) / used - 1, "used": used}


def load_marks(con, max_age_hours=3):
    """{ticker: (yes_bid, yes_ask)} as last seen by resolve_alerts.py, if recent."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='marks'").fetchone():
        return {}
    oldest = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
    return {t: (b, a) for t, b, a in con.execute(
        "SELECT ticker, yes_bid, yes_ask FROM marks WHERE ts >= ?", (oldest,))}


def build(starting_cents=None, label=None):
    con = sqlite3.connect(DB, timeout=30)
    cols = {r[1] for r in con.execute("PRAGMA table_info(alerts)")}
    rows = con.execute(
        "SELECT id, ts, ticker, event_ticker, title, side, entry_cents, score, "
        "reasons, link, result, settled_ts, {} FROM alerts ORDER BY ts ASC".format(
            "category" if "category" in cols else "NULL")).fetchall()
    call_bets = load_call_bets(con)
    marks = load_marks(con)
    con.close()

    start = starting_cents or STARTING_CENTS
    cash = start
    open_pos, closed = [], []
    wins = losses = 0
    peak = start
    max_dd = 0.0
    curve = []
    event_exposure = defaultdict(int)
    skipped_cap = 0

    def open_cost():
        return sum(p["stake"] for p in open_pos)

    def settle(rec, result, at, floor=None):
        nonlocal cash, wins, losses, peak, max_dd
        if result == "WIN":
            payout = round(rec["contracts"] * 100)
            cash += payout - rec["fee"]
            pnl = payout - rec["stake"] - rec["fee"]
            wins += 1
        else:
            cash -= rec["fee"]
            pnl = -rec["stake"] - rec["fee"]
            losses += 1
        if floor is not None:
            cash = max(cash, floor)
        equity = cash + open_cost()
        peak = max(peak, equity)
        if peak:
            max_dd = max(max_dd, (peak - equity) / peak)
        rec.update({"result": result, "pnl": pnl, "equity": equity})
        closed.append(rec)
        curve.append((at, equity))
        return pnl

    # --- Before RISK_TS: exactly the old rules, frozen as they stood then -----
    for (aid, ts, ticker, ev, title, side, entry_c, score, reasons, link, result,
         settled_ts, _) in rows:
        if ts >= RISK_TS:
            break
        if entry_c is None or not (1 <= entry_c <= 99):
            continue
        equity = cash + open_cost()
        if ts >= STAKE_CHANGE_TS:
            stake = max(MIN_STAKE_CENTS, round(NEW_STAKE_PCT * equity))
        else:
            stake = round(stake_pct(score or 0) * equity)
            stake = max(MIN_STAKE_CENTS, min(stake, MAX_STAKE_CENTS))

        # per-event concentration cap
        ev_key = ev or ticker
        if event_exposure[ev_key] + stake > EVENT_CAP_PCT * equity:
            skipped_cap += 1
            continue
        stake = min(stake, max(0, cash - 100))
        if stake < MIN_STAKE_CENTS // 2:
            continue

        contracts = stake / entry_c
        rec = {"id": aid, "ts": ts, "ticker": ticker, "event": ev_key, "title": title,
               "side": side, "entry": entry_c, "score": score or 0,
               "stake": stake, "contracts": contracts, "fee": fee_cents(contracts, entry_c),
               "link": link, "new": False}

        cash -= stake
        if result in ("WIN", "LOSS") and (settled_ts or "") < RISK_TS:
            settle(rec, result, ts, floor=0)
        else:
            event_exposure[ev_key] += stake
            open_pos.append(rec)

    # --- From RISK_TS on: every event in the order it really happened, so a bet
    #     is only ever decided on what was known at that moment ----------------
    outcome = {r[0]: (r[11], r[10]) for r in rows if r[10] in ("WIN", "LOSS")}
    outcome.update((b["id"], (b["settled_ts"], b["result"])) for b in call_bets if b["result"])
    at_cutoff = cash + open_cost()
    new_pnl = new_peak = 0
    stopped = None
    decision = {}

    def settle_until(ts):
        nonlocal new_pnl, new_peak, stopped
        due = sorted(((outcome[p["id"]][0] or "", p["id"]) for p in open_pos if p["id"] in outcome),
                     key=lambda x: (x[0], str(x[1])))
        for at, aid in due:
            if ts is not None and at > ts:
                break
            rec = next(p for p in open_pos if p["id"] == aid)
            open_pos.remove(rec)
            pnl = settle(rec, outcome[aid][1], at)
            if rec["new"]:
                new_pnl += pnl
                new_peak = max(new_peak, new_pnl)
                if not stopped and new_peak - new_pnl >= STOP_LOSS_PCT * at_cutoff:
                    stopped = at

    def refuse(stake, ticker):
        """Why the account would not put `stake` on this market right now, or None."""
        equity = cash + open_cost()
        fam = rules.family(ticker)
        on_family = sum(p["stake"] for p in open_pos if rules.family(p["ticker"]) == fam)
        if stopped:
            return "betting is stopped"
        if open_cost() + stake > MAX_DEPLOYED_PCT * equity:
            return "half the account is already in open bets"
        if on_family + stake > FAMILY_CAP_PCT * equity:
            return "enough riding on {} already".format(
                "this series" if fam == rules.series_of(ticker) else fam)
        if stake < 1 or cash < stake:
            return "no free cash"
        return None

    offered = [{"id": aid, "ts": ts, "ticker": ticker, "event": ev or ticker, "title": title,
                "side": side, "entry": entry_c, "score": score or 0, "link": link}
               for (aid, ts, ticker, ev, title, side, entry_c, score, _, link, _, _, _) in rows
               if ts >= RISK_TS and entry_c is not None and 1 <= entry_c <= 99]
    for bet in sorted(offered + call_bets, key=lambda b: b["ts"]):
        settle_until(bet["ts"])
        if "stake" not in bet:              # an alert: the account picks the size
            stake = round(RISK_STAKE_PCT * (cash + open_cost()))
            contracts = stake / bet["entry"]
            bet.update(stake=stake, contracts=contracts, fee=fee_cents(contracts, bet["entry"]))
        if bet["score"] is not None and bet["ts"] >= WATCH_TS:
            why = WATCH_WHY
        else:
            why = refuse(bet["stake"], bet["ticker"])
        decision[bet["id"]] = why or "bet"
        if not why:
            cash -= bet["stake"]
            open_pos.append(dict(bet, new=True))
    settle_until(None)

    # The old rules booked a result the moment the bet opened, which drew a peak that never
    # existed. Same bets and results here, in the order Kalshi really paid them.
    closed.sort(key=lambda r: outcome[r["id"]][0] or "")
    value = peak = start
    max_dd, curve = 0.0, []
    for rec in closed:
        value += rec["pnl"]
        peak = max(peak, value)
        max_dd = max(max_dd, (peak - value) / peak)
        rec["equity"] = value
        curve.append((outcome[rec["id"]][0], value))

    equity = cash + open_cost()
    # What someone would pay for the open bets right now. Only shown, never used to
    # decide or size a bet. Without a recent quote a bet counts at what was paid.
    for p in open_pos:
        quote = marks.get(p["ticker"])
        p["now"] = None if not quote else round(100 * (quote[0] if p["side"] == "YES" else 1 - quote[1]), 1)
        p["worth"] = p["stake"] if p["now"] is None else round(p["contracts"] * p["now"])
    n = wins + losses
    # measured over ALL settled alerts, whether or not the account could afford them
    sig = measure([(r[6], r[10] == "WIN") for r in rows if r[10] in ("WIN", "LOSS") and r[6]])
    by_type = defaultdict(list)
    for r in rows:
        if r[10] in ("WIN", "LOSS") and r[6] and r[1] >= RISK_TS:
            by_type[r[12] or "Other"].append((r[6], r[10] == "WIN"))
    fresh = measure([x for v in by_type.values() for x in v])

    return {
        "stats": {
            "equity": equity, "cash": cash, "start": start,
            # the entry fee of an open bet is only booked when it settles, so take it off here
            "worth": cash + sum(p["worth"] - p["fee"] for p in open_pos),
            "label": label or "Main",
            "return_pct": (equity - start) / start,
            "trades": n, "wins": wins, "losses": losses,
            "win_rate": (wins / n) if n else 0,
            "signal_n": sig["n"], "signal_wins": sig["wins"],
            "signal_rate": sig["won"], "signal": sig, "fresh": fresh,
            "open": len(open_pos), "open_exposure": open_cost(),
            "peak": peak, "max_dd": max_dd, "skipped_cap": skipped_cap,
            "total_alerts": len(rows),
            "new_pnl": new_pnl, "new_open": sum(1 for p in open_pos if p["new"]),
            "new_settled": sum(1 for c in closed if c["new"]), "stopped": stopped,
            "stop_at": STOP_LOSS_PCT * at_cutoff,
            "by_type": {k: measure(v) for k, v in by_type.items()},
            "calls": measure_calls(call_bets),
            "no_bet": Counter(v for v in decision.values() if v != "bet"),
        },
        "closed": closed, "open": open_pos, "curve": curve, "decision": decision, "refuse": refuse,
    }


def decision_text(alert_id):
    """What the paper account did with this alert, for the Telegram message."""
    d = build(load_accounts()[0].get("paper_bankroll_cents"))
    why = d["decision"][alert_id]
    if why == "bet":
        rec = next(p for p in d["open"] if p["id"] == alert_id)
        return "bet {} on this".format(fmt(rec["stake"]))
    return "no bet, " + why


def call_terms(ticker):
    """For calls.py: (dollars per word, why the account would not bet right now or None)."""
    d = build(load_accounts()[0].get("paper_bankroll_cents"))
    stake = round(RISK_STAKE_PCT * d["stats"]["equity"])
    return stake / 100.0, d["refuse"](stake, ticker)


def call_decisions():
    """For calls.py: {call_bets id: "bet" or why the account passed}."""
    d = build(load_accounts()[0].get("paper_bankroll_cents"))
    return {int(k[4:]): v for k, v in d["decision"].items() if str(k).startswith("call")}


def report(starting_cents=None, label=None):
    d = build(starting_cents, label)
    s = d["stats"]
    print("Kalshi Paper Trader [{}]  ({:%Y-%m-%d %H:%M UTC})".format(
        s.get("label", "Main"), datetime.now(timezone.utc)))
    print("  Start           : " + fmt(s["start"]))
    print("  Account value   : {} at today's prices, {} with open bets at what was paid".format(
        fmt(s["worth"]), fmt(s["equity"])))
    print("  Return          : {:+.1f}% at today's prices, {:+.1f}% at what was paid".format(
        (s["worth"] / s["start"] - 1) * 100, s["return_pct"] * 100))
    for name, m in (("All alerts      ", s["signal"]), ("Since new rules ", s["fresh"])):
        print("  {}: won {:.1%}, needed {:.1%} to break even  ({} settled, {:+.1%} per bet)".format(
            name, m["won"], m["needed"], m["n"], m["roi"]))
    c = s["calls"]
    print("  Earnings calls  : won {:.1%}, needed {:.1%}  ({} words settled, {:+.1%} on {} used)".format(
        c["won"], c["needed"], c["n"], c["roi"], fmt(c["used"])))
    print("  New-rule bets   : {} settled ({}), {} open{}".format(
        s["new_settled"], fmt(s["new_pnl"]), s["new_open"],
        "  ** STOPPED {} **".format(s["stopped"][:16]) if s["stopped"] else ""))
    print("  Account trades  : {}  ({}W/{}L, {:.1%})".format(
        s["trades"], s["wins"], s["losses"], s["win_rate"]))
    print("  Open positions  : {}  ({})".format(s["open"], fmt(s["open_exposure"])))
    print("  Max drawdown    : -{:.1f}%".format(s["max_dd"] * 100))
    print("  Alerts total    : {} (skipped by event cap: {})".format(
        s["total_alerts"], s["skipped_cap"]))


def svg_curve(curve, w=920, h=220, start=None):
    if len(curve) < 2:
        return '<div class="muted">Not enough settled trades yet to draw a curve.</div>'
    vals = [c[1] for c in curve]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi = lo + 1
    pad, n = 8, len(vals)
    xs = lambda i: pad + i * (w - 2 * pad) / (n - 1)
    ys = lambda v: h - pad - (v - lo) * (h - 2 * pad) / (hi - lo)
    pts = " ".join("{:.1f},{:.1f}".format(xs(i), ys(v)) for i, v in enumerate(vals))
    base_v = start or STARTING_CENTS
    up = vals[-1] >= base_v
    col = "#2ecc71" if up else "#e74c3c"
    base = ""
    if lo <= base_v <= hi:
        by = ys(base_v)
        base = ('<line x1="{}" y1="{:.1f}" x2="{}" y2="{:.1f}" stroke="#555" '
                'stroke-dasharray="4 4" stroke-width="1"/>').format(pad, by, w - pad, by)
    return ('<svg viewBox="0 0 {} {}" width="100%" preserveAspectRatio="none">'
            '{}<polyline points="{}" fill="none" stroke="{}" stroke-width="2"/>'
            '<text x="{}" y="14" fill="#888" font-size="11">{}</text>'
            '<text x="{}" y="{}" fill="#888" font-size="11">{}</text></svg>').format(
        w, h, base, pts, col, pad, fmt(hi), pad, h - 2, fmt(lo))


def render(d):
    s = d["stats"]
    ret = s["worth"] / s["start"] - 1
    col = "#2ecc71" if ret >= 0 else "#e74c3c"
    sign = "+" if ret >= 0 else ""

    def esc(t):
        return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

    def score_text(t):
        return "call" if t["score"] is None else "{:.0f}".format(t["score"])

    rows_html = ""
    for t in reversed(d["closed"][-60:]):
        mark = "✅" if t["result"] == "WIN" else "❌"
        pc = "#2ecc71" if t["pnl"] >= 0 else "#e74c3c"
        rows_html += (
            '<tr><td class="hide-sm">{}</td><td>{}</td>'
            '<td class="mkt" title="{}">{}</td>'
            '<td class="hide-sm">{}</td><td class="r hide-sm">{}</td>'
            '<td class="r hide-sm">{}¢</td><td class="r">{}</td>'
            '<td class="r" style="color:{}">{}{}</td>'
            '<td class="r hide-sm">{}</td></tr>').format(
            t["ts"][5:16], mark, esc(t["title"]), esc(t["title"])[:80],
            t["side"], score_text(t), t["entry"], fmt(t["stake"]),
            pc, "+" if t["pnl"] >= 0 else "", fmt(t["pnl"]), fmt(t["equity"]))

    open_html = ""
    for t in d["open"][:25]:
        open_html += (
            '<tr><td class="hide-sm">{}</td><td class="mkt" title="{}">{}</td>'
            '<td>{}</td><td class="r hide-sm">{}¢</td><td class="r hide-sm">{}</td>'
            '<td class="r">{}</td><td class="r" style="color:{}">{}</td></tr>').format(
            t["ts"][5:16], esc(t["title"]), esc(t["title"])[:80], t["side"], t["entry"],
            "?" if t["now"] is None else "{:.0f}¢".format(t["now"]), fmt(t["stake"]),
            "#2ecc71" if t["worth"] >= t["stake"] else "#e74c3c", fmt(t["worth"]))
    if not open_html:
        open_html = '<tr><td colspan="7" class="muted">No open positions.</td></tr>'

    def verdict(m):
        if not m["n"]:
            return "no settled bets yet"
        return "won {:.1f}%, needed {:.1f}% to break even ({} settled, {:+.1f}% per bet)".format(
            m["won"] * 100, m["needed"] * 100, m["n"], m["roi"] * 100)

    c = s["calls"]
    call_line = "no settled bets yet" if not c["n"] else (
        "won {:.1f}%, needed {:.1f}% ({} words settled, {:+.1f}% on {} used)".format(
            c["won"] * 100, c["needed"] * 100, c["n"], c["roi"] * 100, fmt(c["used"])))
    waiting = d["refuse"](round(RISK_STAKE_PCT * s["equity"]), "-")
    status = ("\U0001F6D1 Stopped on {}: these bets lost {}".format(
        s["stopped"][:10], fmt(s["stop_at"])) if s["stopped"]
        else "\u23F8 Not betting: " + waiting if waiting else "\u2705 Betting on earnings calls only")
    types = "".join('<tr><td class="dim">&nbsp;&nbsp;{}</td><td class="r">{}</td></tr>'.format(
        esc(k), verdict(m)) for k, m in sorted(s["by_type"].items(), key=lambda x: -x[1]["n"]))
    no_bet = " &middot; ".join("{} {}".format(n, esc(w)) for w, n in s["no_bet"].most_common()) or "none"

    return """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kalshi Paper Trader</title>
<style>
*{{box-sizing:border-box}}
body{{background:#0d1117;color:#e6edf3;margin:0;padding:14px;
 font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;-webkit-text-size-adjust:100%}}
h1{{font-size:18px;margin:0 0 4px}}
.sub{{color:#8b949e;font-size:12px;margin-bottom:16px;line-height:1.5}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:18px}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:12px 14px}}
.card .label{{color:#8b949e;font-size:11px;text-transform:uppercase;letter-spacing:.4px}}
.card .value{{font-size:22px;font-weight:600;margin-top:5px;line-height:1.15}}
.card .value span{{font-size:13px;color:#8b949e}}
.panel{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px;margin-bottom:16px}}
.panel h2{{font-size:13px;margin:0 0 10px;color:#c9d1d9;text-transform:uppercase;letter-spacing:.4px}}
.tablewrap{{overflow-x:auto;-webkit-overflow-scrolling:touch}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th,td{{text-align:left;padding:7px 8px;border-bottom:1px solid #21262d;white-space:nowrap}}
th{{color:#8b949e;font-weight:500;font-size:10.5px;text-transform:uppercase}}
td.r,th.r{{text-align:right;font-variant-numeric:tabular-nums}}
td.mkt{{color:#c9d1d9;max-width:46vw;overflow:hidden;text-overflow:ellipsis}}
.muted{{color:#6e7681;text-align:center;padding:16px}}
.dim{{color:#8b949e}}
.wrap td{{white-space:normal}}
.legend{{color:#8b949e;font-size:11.5px;margin-top:10px;line-height:1.6}}
.warn{{background:#2d2212;border:1px solid #6b4d1a;color:#e0b968;border-radius:8px;
 padding:10px 12px;font-size:12px;margin-bottom:16px;line-height:1.5}}
@media(min-width:700px){{body{{padding:24px}}h1{{font-size:22px}}.card .value{{font-size:26px}}td.mkt{{max-width:440px}}}}
@media(max-width:560px){{.hide-sm{{display:none}}td.mkt{{max-width:54vw}}}}
</style></head><body>
<h1>\U0001F4C8 Kalshi Paper Trader</h1>
<div class="sub">Simulated account · funded {start} · <b>Kalshi only</b> ·
 small flat bets · settles on real Kalshi outcomes ·
 <span class="muted">updated {now:%Y-%m-%d %H:%M UTC}</span></div>

<div class="warn"><b>Paper money.</b> No real funds are at risk. Since 2026-12-30 the
 account bets only on offers left up during earnings calls, the one idea here that made
 money in a year of replays. The alerts broke even at best, so they are sent and measured
 but no longer bet on. An experiment in progress, not a track record.</div>

<div class="cards">
 <div class="card"><div class="label">Account Value</div><div class="value">{worth}</div>
   <div class="legend" style="margin-top:4px">at today's prices &middot; {equity} at what was paid</div></div>
 <div class="card"><div class="label">Return</div><div class="value" style="color:{col}">{sign}{ret:.1f}%</div>
   <div class="legend" style="margin-top:4px">{retpaid:+.1f}% at what was paid</div></div>
 <div class="card"><div class="label">Cash Free</div><div class="value">{cash}</div></div>
 <div class="card"><div class="label">Won vs Needed</div>
   <div class="value">{sigrate:.1f}%<span> / {needed:.1f}%</span></div></div>
 <div class="card"><div class="label">Account Trades</div>
   <div class="value">{trades}<span> ({w}W/{l}L)</span></div></div>
 <div class="card"><div class="label">Max Drawdown</div>
   <div class="value" style="color:#e0a458">-{dd:.1f}%</div></div>
 <div class="card"><div class="label">In Open Bets</div>
   <div class="value">{openexp}<span> ({openn})</span></div></div>
</div>

<div class="panel"><h2>New Rules Since {cutoff}</h2>
<table class="wrap">
<tr><td>Status</td><td class="r">{status}</td></tr>
<tr><td>Alerts since the new rules</td><td class="r">{fresh}</td></tr>
{types}
<tr><td>Earnings-call offers</td><td class="r">{call_line}</td></tr>
<tr><td>Profit from new-rule bets</td><td class="r">{newpnl} <span class="dim">({newset} settled, {newopen} open)</span></td></tr>
<tr><td>Every alert since the start</td><td class="r">{allsig}</td></tr>
</table>
<div class="legend">{stake:.0f}% of the account per bet &nbsp;|&nbsp; at most {deployed:.0f}% in open bets &nbsp;|&nbsp;
 at most {famcap:.0f}% on bets that move together &nbsp;|&nbsp; stops if these bets lose {stoploss:.0f}% of the account &nbsp;|&nbsp;
 no bet on: {nobet}</div></div>

<div class="panel"><h2>Equity Curve &mdash; {start} → {equity}</h2>
{curve}
<div class="legend">Open bets count at what was paid &nbsp;|&nbsp; Bet size: {stake:.0f}% of the account since {cutoff}, {newpct:.0f}% from {oldcutoff}, {oldpct:.1f}% before that &nbsp;|&nbsp;
 Kalshi fees on &nbsp;|&nbsp; filters: no sports, no crypto or weather, no 15-min direction markets</div></div>

<div class="panel"><h2>Open Positions ({openn})</h2><div class="tablewrap"><table>
<tr><th class="hide-sm">Time</th><th>Market</th><th>Side</th><th class="r hide-sm">Paid</th>
<th class="r hide-sm">Now</th><th class="r">Stake</th><th class="r">Worth now</th></tr>
{open_html}</table></div></div>

<div class="panel"><h2>Settled Trades (last 60)</h2><div class="tablewrap"><table>
<tr><th class="hide-sm">Time</th><th></th><th>Market</th><th class="hide-sm">Side</th>
<th class="r hide-sm">Score</th><th class="r hide-sm">Entry</th><th class="r">Stake</th>
<th class="r">P&amp;L</th><th class="r hide-sm">Equity</th></tr>
{rows_html}</table></div></div>
</body></html>""".format(
        label=s.get("label","Main"), start=fmt(s["start"]), now=datetime.now(timezone.utc), equity=fmt(s["equity"]),
        col=col, sign=sign, ret=ret * 100, retpaid=s["return_pct"] * 100, worth=fmt(s["worth"]), cash=fmt(s["cash"]),
        sigrate=s["signal_rate"] * 100, needed=s["signal"]["needed"] * 100,
        trades=s["trades"], w=s["wins"], l=s["losses"], dd=s["max_dd"] * 100,
        openexp=fmt(s["open_exposure"]), openn=s["open"],
        curve=svg_curve(d["curve"], start=s["start"]), cutoff=RISK_TS[:10],
        oldcutoff=STAKE_CHANGE_TS[:10], newpct=NEW_STAKE_PCT * 100, oldpct=FLAT_STAKE_PCT * 100,
        status=status, fresh=verdict(s["fresh"]), allsig=verdict(s["signal"]),
        call_line=call_line, newpnl=fmt(s["new_pnl"]), newset=s["new_settled"], newopen=s["new_open"],
        stake=RISK_STAKE_PCT * 100, deployed=MAX_DEPLOYED_PCT * 100, famcap=FAMILY_CAP_PCT * 100,
        stoploss=STOP_LOSS_PCT * 100, types=types, nobet=no_bet, open_html=open_html, rows_html=rows_html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--html")
    ap.add_argument("--account", help="account id from accounts.json; omit for all")
    a = ap.parse_args()

    accounts = load_accounts()
    if a.account:
        accounts = [x for x in accounts if x["id"] == a.account] or accounts[:1]

    for acct in accounts:
        bank = acct.get("paper_bankroll_cents", STARTING_CENTS)
        label = acct.get("label", acct.get("id", "Main"))
        if a.html:
            # one dashboard per account: docs/index.html, docs/<id>.html
            base = a.html if os.path.isabs(a.html) else os.path.join(ROOT, a.html)
            if len(accounts) > 1:
                d_, f_ = os.path.split(base)
                base = os.path.join(d_, acct["id"] + ".html")
            os.makedirs(os.path.dirname(base), exist_ok=True)
            with open(base, "w", encoding="utf-8") as f:
                f.write(render(build(bank, label)))
            print("wrote " + base)
        else:
            report(bank, label)
            print()
