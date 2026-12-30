"""
Kalshi-only unusual-activity monitor.

100% Kalshi. No Polymarket. Alerts persist to SQLite, appear on the
dashboard, and are pushed to any configured channel (Telegram / Discord).

Signals (all from Kalshi's public trade feed):
  A) Size shock      - trade size vs rolling market baseline (robust z-score)
  B) Burst           - trade frequency spike
  C) Flow imbalance  - taker_side skew (Kalshi's answer to VPIN)
  D) Price momentum  - move over the recent window
  E) Short-dated     - hours to close (context, not an anomaly signal)

Guardrails carried over from the previous project's expensive mistakes:
  - event-level dedup (one FOMC event across 25 sub-markets cost -52%)
  - no side-flipping on the same event
  - junk-market + sports filters
  - longshot penalty (cheap tails lose after fees)
  - daily cap + per-market cooldown
  - >=2 independent anomaly signals required before any alert
  - feed.py (2026-12-24): reads every trade, not the latest 200 per poll, and
    loads a market's real history before scoring it
  - calls.py (2026-12-25): a second, separate source of paper bets. It works
    during earnings calls and never goes through the score below
  - rules.py (2026-09-16): no crypto price markets, entry 25-88c, settles
    within 14 days, one position per event with no side flips or 24h re-entry.
    Checked against the DB so a restart cannot forget an open position.
"""
import argparse
import heapq
import os
import re
import sqlite3
import statistics
import sys
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import requests
from kalshi_client import KalshiClient
from notifier import notify as send_notification
import calls
import feed
import paper_trader
import rules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "kalshi_alerts.db")

# The account did not blow up on one bad bet - it was ground down. -7.6% per
# trade over 292 trades in three weeks compounds to -63%. Cutting turnover is
# the largest lever available, because the edge is not reliably positive and
# every extra trade pays the fee again.
#
# Turnover is cut with DAILY_CAP, NOT by raising ALERT_THRESHOLD. Raising the
# threshold would be actively harmful: the score is anti-predictive, so the
# 75-79 band is the BEST performing one (n=132, -0.9% ROI) and 95-99 is the
# worst (n=26, -24.8%). Lifting the bar to 80 would throw away the best band
# and keep the worst. Threshold stays at 75 until the score is fixed or
# replaced.
# 2026-09-16: time-to-close no longer contributes points (see score()). Daily
# markets used to get +15 for free, so 75 was really "60 from anomaly signals"
# for crypto/weather and "75 from anomaly signals" for everything else - which
# made a YES alert on any market closing >3 days out mathematically impossible
# (ceiling 35+22+20-8 = 69). Threshold is now 60 for every category alike.
# 2026-11-26: 60 -> 65. The 60-64 band (34 of 35 at exactly 61, mostly YES
# alerts that only just cleared the bar after the YES penalty) went 12-15
# (-$150) through Nov 16, then 0-8 (-$461) on data not seen when it was first
# flagged. Every other band was profitable. This trims the weakest marginal
# alerts at the bottom; it does not chase the top of the score range.
ALERT_THRESHOLD = 65
DAILY_CAP = 10   # was 8; raised 2026-10-11 now that weather no longer eats the cap
MARKET_COOLDOWN = 3600
EVENT_COOLDOWN = 4 * 3600
SIDE_FLIP_WINDOW = 24 * 3600
POLL_SEC = 30
BASELINE_MIN_TRADES = 8
MAX_SIGNAL_AGE_SEC = 180     # older trades still feed the baseline, but are too late to alert on
IDLE_DROP_SEC = 24 * 3600    # forget markets with no trades for a day (reloaded if they wake up)

# Categories we never trade. Uses Kalshi's own event category, which is far more
# reliable than matching ticker substrings.
#   Sports        - match markets are sharp, fast, dominated by specialists.
#   Entertainment - n=11 live, 36% win / -47% ROI, CI upper -5.4%. Awards, chart
#                   positions and reality-TV eliminations resolve on private
#                   information (voting panels, studio decisions) that no amount
#                   of order-flow watching can reach.
#   Mentions      - n=5 live, -52% ROI, CI upper -3.3%. "Will X say word Y" is a
#                   coin flip on speech we cannot forecast; spreads are wide.
# NOTE: Politics/Elections are deliberately NOT blocked. The old Polymarket rule
# banned them, but that was a non-US, crypto-native trader base. On Kalshi the
# traders are US persons on a CFTC venue and the live sample is tiny but
# positive (Politics n=2, Elections n=3). There is no evidence to ban them here.
#
# 2026-09-23: Mentions carries earnings-call word-mention markets
# (KXEARNINGSMENTION*, "What will X say on their earnings call?") alongside
# the celebrity/award/political "what will X say" markets that drove the
# -52% ROI finding above. Those two are different bets - one is about a
# public company's disclosed talking points, the other is unscriptable
# speech - so earnings-mention markets are exempted below (rules.is_earnings_mention)
# rather than lumped in with the rest of the category.
#
# 2026-10-11: Climate and Weather blocked. 148 settled weather alerts across two
# periods: -13.4% (n=77, since 9/27) and -14.0% (n=71, 8/23-9/26) net ROI per
# trade, and weather was 75% of all alerts since the reset - it crowded out
# everything else under the daily cap.
#
# 2026-11-29: Crypto blocked by category. rules.is_crypto only knows ticker
# prefixes, so new coins slipped through (KXHYPED, Hyperliquid daily price,
# alerted twice). The rule was always meant to cover every coin-price market.
BLOCKED_CATEGORIES = {"Sports", "Entertainment", "Mentions", "Climate and Weather", "Crypto"}

# 2026-11-29: YES side blocked; only NO alerts are sent. YES lost in all three
# independent samples we have:
#   live Aug 23-Sep 26      n=189   -15.5% per trade
#   live Oct 11-Nov 29      n= 49   -14.6%   (NO: n=67, +11.6%)
#   1-year full-tape replay n=3,894  -6.7%, CI [-9.5%, -3.6%], both half-years
# The -8 YES penalty in the score only made YES rarer, not better.
ALLOW_YES = False

# Backstop for when the category lookup fails. Series prefixes seen in live alerts.
WEATHER_PREFIXES = ("KXHIGH", "KXLOW", "KXTEMP", "KXRAIN", "KXSNOW", "KXWIND")

# 2026-10-11: no Trump markets, at the owner's request. Approval-rating series
# went 1-5 and Trump markets are one correlated bet on a single person.
# 2026-12-25: matched on the title too. Only the series ticker was checked, so
# "Will Donald Trump make below 5 Truth Social posts" (KXTRUTHSOCIALD) got out.

# Refuse terrible risk/reward. Buying at 98c risks 98c to make 2c -> needs a
# 98%+ hit rate just to break even. Buying at 3c is a lottery ticket.
# Was 12-88. Live result for entries under 20c: 1 win in 23 (4.3% vs 16%
# implied), -$369. Raised to 25 - see rules.py.
MIN_ENTRY_CENTS = rules.MIN_ENTRY_CENTS
MAX_ENTRY_CENTS = rules.MAX_ENTRY_CENTS

JUNK_PREFIXES = ("KXMVE",)

# Range/bucket ladders: "Bitcoin price RANGE on Aug 23" splits one event into a
# strip of narrow buckets, so you need the settle to land inside a band rather
# than merely above or below a strike. Lower base rate, wider spreads, and the
# fee is charged on each leg. KXBTC (the range ladder) went 23.1% win / -52.6%
# ROI over n=26 with a CI upper bound of -14.3% - the strongest negative in the
# sample - while its threshold-style sibling KXBTCD was roughly break-even.
RANGE_SERIES = ("KXBTC",)
RANGE_TITLE = ("price range", "range on", "between")
# Ultra-short crypto/index direction markets ("price up in next 15 mins?").
# These are the coin-flip category that produced 39% win rate / -16% ROI in the
# previous project. Structurally unpredictable; unusual flow carries no edge.
DIRECTION_HINTS = ("15M", "1H", "HOURLY", "UPDOWN")
DIRECTION_TITLE = ("up in next", "up or down")
SPORTS_HINTS = ("GAME", "NFL", "NBA", "MLB", "NHL", "SOCCER", "LIGUE", "LALIGA",
                "SERIEA", "EPL", "UFC", "TENNIS", "GOLF", "NCAA", "CFB", "MLS",
                "BUNDES", "CRICKET", "ESPORT", "VALORANT", "LOL", "CS2", "WC")

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ticker TEXT, event_ticker TEXT,
  title TEXT, side TEXT, entry_cents INTEGER, score REAL, reasons TEXT,
  link TEXT, contracts REAL, result TEXT, settled_ts TEXT, close_ts TEXT,
  category TEXT, signal_cents INTEGER
);
CREATE INDEX IF NOT EXISTS idx_alerts_ticker ON alerts(ticker);
CREATE INDEX IF NOT EXISTS idx_alerts_event ON alerts(event_ticker);
"""


def db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    # Columns added over time; older rows simply have NULL.
    #   close_ts      2026-09-16  so the paper trader can enforce the max horizon
    #   category      2026-12-24  Kalshi's category for the series
    #   signal_cents  2026-12-24  price of the trade that set the alert off
    #                             (entry_cents is now what a buyer has to pay)
    cols = {r[1] for r in c.execute("PRAGMA table_info(alerts)")}
    for col, typ in (("close_ts", "TEXT"), ("category", "TEXT"), ("signal_cents", "INTEGER")):
        if col not in cols:
            c.execute("ALTER TABLE alerts ADD COLUMN {} {}".format(col, typ))
    c.commit()
    return c


def alerts_since(con, iso):
    return con.execute("SELECT COUNT(*) FROM alerts WHERE ts >= ?", (iso,)).fetchone()[0]


def paper_note(alert_id):
    """What the paper account did with an alert. Never allowed to stop the alert."""
    try:
        return paper_trader.decision_text(alert_id)
    except Exception as e:
        print("  paper account lookup failed: " + str(e)[:80])
        return "see dashboard"


def prior_event_alerts(con, event):
    """Every earlier alert on this event, from the DB rather than in-memory
    state, so a service restart cannot forget a position we already hold."""
    return con.execute(
        "SELECT ts, side, result FROM alerts WHERE event_ticker=? ORDER BY ts",
        (event,)).fetchall()


def series_of(t):
    return (t or "").split("-")[0]


def is_junk(t):
    return any(series_of(t).startswith(j) for j in JUNK_PREFIXES)


def is_sports(t):
    s = series_of(t).upper()
    return any(h in s for h in SPORTS_HINTS)


def is_weather(t):
    return series_of(t).upper().startswith(WEATHER_PREFIXES)


def is_range_ladder(ticker, title=""):
    if series_of(ticker).upper() in RANGE_SERIES:
        return True
    tl = (title or "").lower()
    return any(h in tl for h in RANGE_TITLE)


def is_direction(ticker, title=""):
    s = series_of(ticker).upper()
    if any(h in s for h in DIRECTION_HINTS):
        return True
    tl = (title or "").lower()
    return any(h in tl for h in DIRECTION_TITLE)


def is_trump(ticker, title=""):
    return "TRUMP" in (series_of(ticker) + " " + (title or "")).upper()


# In these categories the letters in a ticker mean nothing: NFLX (Netflix) holds NFL,
# KXEARNINGSMENTIONBAC holds NBA, KXLOW is Lowe's.
BUSINESS_CATEGORIES = {"Companies", "Financials", "Economics", "Science and Technology"}


def blocked_by_ticker(series):
    return (is_junk(series) or is_direction(series) or is_trump(series)
            or rules.is_crypto(series) or is_range_ladder(series))


def blocked_by_category(series, category, title):
    if category == "Mentions" and rules.is_earnings_mention(series, title):
        return False
    if category not in BUSINESS_CATEGORIES and (is_sports(series) or is_weather(series)):
        return True
    return category in BLOCKED_CATEGORIES or is_trump(series, title)


_TICKER_DATE = re.compile(r"-(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})(?:-|$)")


def ticker_date(event_ticker):
    """'KXEARNINGSMENTIONPANW-26NOV18' -> '2026-11-18T23:59:00+00:00' (end of
    day, so the call itself is never treated as already past)."""
    m = _TICKER_DATE.search((event_ticker or "").upper())
    if not m:
        return None
    try:
        d = datetime.strptime(m.group(1) + m.group(2) + m.group(3), "%y%b%d")
    except ValueError:
        return None
    return d.replace(hour=23, minute=59, tzinfo=timezone.utc).isoformat()


def earliest_date(*isos):
    best = None
    for s in isos:
        if not s:
            continue
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            continue
        if best is None or dt < best[0]:
            best = (dt, s)
    return best[1] if best else None


# Owner's watchlist: ping on EVERY trade in these markets, regardless of score,
# rules or DAILY_CAP. Matched on ticker or title, so new series are picked up
# automatically. Watch pings never touch the alerts table, so they don't open
# paper positions.
WATCH_TERMS = ()            # empty = watchlist off; e.g. ("PANW", "PALO ALTO")
WATCH_BIG_USD = 100          # trades at least this size get a whale marker


def is_watched(ticker, title=""):
    hay = ((ticker or "") + " " + (title or "")).upper()
    return any(w in hay for w in WATCH_TERMS)


def format_watch(batch):
    """One Telegram message for all watched trades seen in a poll.
    batch: [(trade, meta), ...] oldest first. Returns (title, body, link)."""
    by_market = {}
    for t, meta in batch:
        by_market.setdefault(t.get("ticker"), (meta, []))[1].append(t)

    first_tk, (first_meta, _) = next(iter(by_market.items()))
    total_usd, lines = 0.0, []
    for tk, (meta, trades) in by_market.items():
        lines.append("\U0001F5E3️ **“{}”**".format(meta.get("yes_sub") or tk))
        for t in trades:
            n = float(t.get("count_fp") or 0)
            yes_p = float(t.get("yes_price_dollars") or 0)
            if t.get("taker_side") == "yes":
                icon, side, p = "\U0001F7E2", "YES", yes_p
            else:
                icon, side = "\U0001F534", "NO"
                p = float(t.get("no_price_dollars") or (1 - yes_p))
            usd = n * p
            total_usd += usd
            whale = "  \U0001F40B" if usd >= WATCH_BIG_USD else ""
            lines.append("{} Bought **{}** · {:,.0f} @ {:.0f}¢ = **${:,.2f}**{}".format(
                icon, side, n, p * 100, usd, whale))
        lines.append("   Now ≈ YES {:.0f}¢".format(
            float(trades[-1].get("yes_price_dollars") or 0) * 100))
        lines.append("")

    head = ["**" + (first_meta.get("title") or first_tk) + "**"]
    occ = first_meta.get("occurrence")
    if occ:
        try:
            h = (datetime.fromisoformat(occ.replace("Z", "+00:00"))
                 - datetime.now(timezone.utc)).total_seconds() / 3600.0
            head.append("⏱️ Event " + _fmt_close(h) if h > 0 else "⏱️ Event underway / done")
        except Exception:
            pass
    head.append("")

    n_tr = len(batch)
    title = "\U0001F440 PANW WATCH · {} new trade{} · ${:,.0f}".format(
        n_tr, "" if n_tr == 1 else "s", total_usd)
    body = "\n".join(head + lines) + "\n\U0001F552 " + datetime.now(timezone.utc).strftime("%H:%M UTC")
    return title, body, kalshi_url(series_of(first_tk), first_meta.get("event"))


DASHBOARD_URL = os.getenv(
    "PAPER_DASHBOARD_URL", "https://nazargeldy.github.io/kalshi-paper-trader/")


def kalshi_url(series, event):
    if series and event:
        return "https://kalshi.com/markets/" + series.lower() + "/" + event.lower()
    return "https://kalshi.com/markets"


def _fmt_close(hours):
    """Human-readable time-to-close for the alert body."""
    if hours is None:
        return "unknown"
    if hours < 1:
        return "in {:.0f} min".format(max(1, hours * 60))
    if hours < 24:
        return "in {:.0f}h".format(hours)
    return "in {:.0f}d".format(hours / 24.0)


def notify(title, body, link=None):
    """Alert sink: stdout + every configured channel (Telegram / Discord).
    Uses a Telegram BOT token and a Discord WEBHOOK - never user accounts."""
    print(title + " | " + body.replace(chr(10), " ")[:160])
    try:
        send_notification(title, body, url=link)
    except Exception as e:
        print("notify error: " + str(e)[:100])
    return True


class Baselines:
    """Rolling per-market state used for anomaly scoring."""

    def __init__(self):
        self.sizes = defaultdict(lambda: deque(maxlen=200))
        self.times = defaultdict(lambda: deque(maxlen=400))
        self.prices = defaultdict(lambda: deque(maxlen=200))
        self.flow = defaultdict(lambda: deque(maxlen=100))

    def add(self, tk, size, ts, price, taker_yes):
        self.sizes[tk].append(size)
        self.times[tk].append(ts)
        self.prices[tk].append(price)
        self.flow[tk].append(1 if taker_yes else -1)

    def score(self, tk, size, price, hours_to_close):
        s = 0
        reasons = []
        hits = 0
        _fl0 = list(self.flow[tk])
        side_dir = "YES" if sum(_fl0) > 0 else "NO"

        sizes = list(self.sizes[tk])
        if len(sizes) >= BASELINE_MIN_TRADES:
            med = statistics.median(sizes)
            mad = statistics.median([abs(x - med) for x in sizes]) or 1.0
            z = (size - med) / (1.4826 * mad + 1e-9)
            if z >= 8:
                s += 35; hits += 1; reasons.append("Trade size {:.0f}x above normal".format(z))
            elif z >= 5:
                s += 24; hits += 1; reasons.append("Trade size {:.0f}x above normal".format(z))
            elif z >= 3:
                s += 12; hits += 1; reasons.append("Trade size {:.0f}x above normal".format(z))

        ts_list = list(self.times[tk])
        if len(ts_list) >= BASELINE_MIN_TRADES:
            now = ts_list[-1]
            last_1m = sum(1 for t in ts_list if now - t <= 60)
            last_60m = max(1, sum(1 for t in ts_list if now - t <= 3600))
            rate = last_1m / max(last_60m / 60.0, 0.5)
            if rate >= 10:
                s += 22; hits += 1; reasons.append("{:.0f}x trade-frequency spike".format(rate))
            elif rate >= 5:
                s += 14; hits += 1; reasons.append("{:.0f}x trade-frequency spike".format(rate))

        # Order-flow imbalance: DISABLED as a scoring signal.
        # Live result over 62 settled alerts: alerts containing it went 35.3%
        # win / -49.7% ROI, CI[-81.5%,-14.4%] - the only statistically
        # significant finding in the sample, and it is negative. Excluding it
        # lifted the rest to 57.8% / +26.7%.
        # Mechanism: heavy one-sided TAKER flow means someone is crossing the
        # spread for immediacy. That is liquidity-demanding, not informed - you
        # enter right after the price was pushed against you. Unlike Polymarket
        # (where wallets are visible and identity carries information), Kalshi
        # flow is anonymous, so aggression is all we see.
        # Kept as an informational tag only; contributes no score and no hit.
        fl = list(self.flow[tk])
        if len(fl) >= 12:
            imb = abs(sum(fl)) / len(fl)
            side = "YES" if sum(fl) > 0 else "NO"
            if imb >= 0.80:
                reasons.append("(fyi) one-sided flow {:.0%} {} takers".format(imb, side))

        pr = list(self.prices[tk])
        if len(pr) >= 10:
            delta = (pr[-1] - pr[0]) * 100
            if abs(delta) >= 15:
                s += 20; hits += 1; reasons.append("Price moved {:+.0f}c".format(delta))
            elif abs(delta) >= 8:
                s += 12; hits += 1; reasons.append("Price moved {:+.0f}c".format(delta))

        # Time-to-close is CONTEXT ONLY - it says nothing about whether the
        # flow is informed. It used to add up to 18 points, which handed every
        # daily crypto/weather market a head start and starved Economics,
        # Politics, Companies, Science etc. of alerts (65% of live trades were
        # BTC/ETH). Kept as a tag so the alert still shows the horizon.
        if hours_to_close is not None:
            if hours_to_close <= 2:
                reasons.append("(fyi) closes within 2 hours")
            elif hours_to_close <= 24:
                reasons.append("(fyi) closes within 24 hours")
            elif hours_to_close <= 72:
                reasons.append("(fyi) closes within 3 days")

        # Lesson from the last project: cheap longshots lose badly after fees.
        cents = price * 100
        if cents <= 10 or cents >= 90:
            s -= 12
            reasons.append("Longshot penalty ({:.0f}c)".format(cents))
        elif cents <= 20 or cents >= 80:
            s -= 4

        # YES-side penalty. Every signal we have fires on unusual SIZE or SPEED,
        # and on a retail venue that flow skews toward buying YES - people stake
        # on things happening, not on them failing. So "big trade just went
        # through" is disproportionately a crowd-following buy signal, and we
        # were taking the same side as the crowd. Live split over 292 settled:
        #   YES n=189  41.8% win  -15.5% ROI
        #   NO  n=103  52.4% win   +7.0% ROI
        # A penalty rather than an outright ban: the NO CI still straddles zero,
        # so this leans against YES without betting the system on n=103.
        if side_dir == "YES":
            s -= 8
            reasons.append("YES-side penalty (crowd-following bias)")

        raw = min(s, 100)
        return (min(raw, 45) if hits < 2 else raw), reasons, hits


def quote_cents(m, side):
    """What a buyer pays for `side` right now, in cents; None if nobody is selling."""
    try:
        ask = float(m.get("yes_ask_dollars" if side == "YES" else "no_ask_dollars") or 0)
    except (TypeError, ValueError):
        return None
    return round(ask * 100) if 0 < ask < 1 else None


def closes_at(m, em):
    """Earnings-mention markets: Kalshi leaves close_time months out as a
    placeholder until the market settles (Alphabet's Oct 29 call showed a Mar
    2027 close), which tripped the horizon rule on every one. The real date is
    occurrence_datetime - except when that is a placeholder too (Palo Alto's
    Nov 18 call showed Feb 2027), so take the earlier of it and the date in the
    event ticker."""
    if em:
        d = earliest_date(m.get("occurrence_datetime"), ticker_date(m.get("event_ticker")))
        if d:
            return d
    # On company and home-price markets close_time has become a far deadline (Feb 1 for a
    # figure due Jan 5). Use Kalshi's expected date when that is earlier and still ahead.
    d = earliest_date(m.get("close_time"), m.get("expected_expiration_time"))
    left = rules.hours_to_close(d, datetime.now(timezone.utc).isoformat())
    return d if left is not None and left > 0 else m.get("close_time")


def alert_text(m, side, label, entry_c, size, paid, score, hits, reasons, htc, note):
    heat = "\U0001F525" * (3 if score >= 95 else 2 if score >= 85 else 1)
    return "\U0001F6A8 " + m["title"][:200], (
        "{} **Side:** {} ({})  @  **{}¢**\n"
        "\U0001F4E6 **Order:** {:,.0f} contracts (${:,.0f})\n"
        "{} **Score:** {:.0f}/100  ({} signals)\n"
        "⏱️ **Closes:** {}\n"
        "\U0001F9EA **Paper account:** {}\n\n"
        "\U0001F4CA **Why flagged:**\n{}\n"
        "\U0001F4C8 [Paper-trade dashboard]({})"
    ).format("\U0001F7E2" if side == "YES" else "\U0001F534", side, label, entry_c, size,
             paid, heat, score, hits, _fmt_close(htc), note,
             "".join("   • " + r + "\n" for r in reasons), DASHBOARD_URL)


def call_desk(cli, con, dry_run):
    def say(title, body, event):
        if dry_run:
            print(title + " | " + body.replace(chr(10), " "))
        else:
            notify(title, body + "\n\U0001F4C8 [Paper-trade dashboard]({})".format(DASHBOARD_URL),
                   link=kalshi_url(series_of(event), event))
    return calls.CallDesk(cli, sqlite3.connect(":memory:") if dry_run else con, say,
                          paper_trader.call_terms, paper_trader.call_decisions)


def safely(step, *args):
    """Trouble at the call desk must never stop the alerts."""
    try:
        step(*args)
    except Exception as e:
        print("call desk, {}: {}: {}".format(step.__name__, type(e).__name__, str(e)[:100]))


def run(dry_run=False, once=False, threshold=ALERT_THRESHOLD, max_polls=None):
    cli = KalshiClient()
    con = db()
    base = Baselines()
    series = feed.SeriesFilter(cli, con, blocked_by_ticker, blocked_by_category)
    tape = feed.TradeFeed(cli, series)
    desk = call_desk(cli, con, dry_run)
    ready = set()        # markets whose real history is loaded; only these are scored
    waiting = {}         # markets still to load -> biggest new trade in dollars
    last_trade = {}
    never = set()        # markets a title rule rules out for good
    market_cd, event_cd, event_side = {}, {}, {}
    cap_day = datetime.now(timezone.utc).date()
    # Counted from the database, so a restart cannot reset the daily cap.
    sent_today = alerts_since(con, cap_day.isoformat())

    print("Kalshi monitor starting (threshold={}, dry_run={})".format(threshold, dry_run))
    print("Kalshi monitor online. Alerts -> SQLite + dashboard + " + str(__import__("notifier").status()))

    poll = 0
    while True:
        poll += 1
        now = time.time()
        if datetime.now(timezone.utc).date() != cap_day:
            cap_day = datetime.now(timezone.utc).date()
            sent_today = 0
        try:
            new = tape.poll()
        except Exception as e:
            print("poll {}: fetch error {}".format(poll, e))
            if once or (max_polls and poll >= max_polls):
                break
            time.sleep(POLL_SEC)
            continue
        if not tape.complete:
            print("poll {}: more than {} pages of trades, skipped the oldest".format(
                poll, feed.MAX_PAGES))
        safely(desk.fill, tape.prints)

        for tk, trades in new.items():
            last_trade[tk] = trades[-1][0]
            if tk not in ready:
                waiting[tk] = max(waiting.get(tk, 0), max(c[4] for c in trades))
        for tk in heapq.nlargest(feed.HISTORY_PER_POLL, waiting, key=waiting.get):
            try:
                past = tape.history(tk)
            except Exception as e:
                print("poll {}: history error {}".format(poll, e))
                break
            for ts, price, size, yes, _ in past:
                base.add(tk, size, ts, price, yes)
            safely(desk.seen, tk, past)
            ready.add(tk)
            del waiting[tk]

        watch_batch = []
        # Oldest first across markets; within a market the feed's order is kept.
        rows = sorted(((c[0], tk) + c[1:] for tk in new if tk in ready for c in new[tk]),
                      key=lambda r: r[:2])
        for ts, tk, price, size, yes, paid in rows:
            base.add(tk, size, ts, price, yes)
            safely(desk.seen, tk, ((ts, price),))
            if WATCH_TERMS and poll > 1 and is_watched(tk, series.meta.get(series_of(tk), ("", ""))[1]):
                watch_batch.append(({"ticker": tk, "count_fp": size, "yes_price_dollars": price,
                                     "taker_side": "yes" if yes else "no"}, None))
            if tk in never or now - ts > MAX_SIGNAL_AGE_SEC:
                continue
            score, _, _ = base.score(tk, size, price, None)
            if score < threshold or now - market_cd.get(tk, 0) < MARKET_COOLDOWN:
                continue

            try:
                m = feed.get(cli, "/trade-api/v2/markets/" + tk).get("market", {})
            except Exception as e:
                print("  market lookup failed {}: {}".format(tk, str(e)[:60]))
                continue
            title = m["title"] = (m.get("title") or tk).replace("**", "")   # Kalshi marks bold words
            category = series.category(series_of(tk))
            em = category == "Mentions" and rules.is_earnings_mention(tk, title)
            eff_close = closes_at(m, em)
            now_iso = datetime.now(timezone.utc).isoformat()
            htc = rules.hours_to_close(eff_close, now_iso)
            if (is_trump(tk, title) or is_direction(tk, title) or is_range_ladder(tk, title)
                    or rules.is_crypto(tk, title) or (htc is not None and htc < 0)):
                never.add(tk)
                continue
            score, reasons, hits = base.score(tk, size, price, htc)

            ev = m.get("event_ticker") or tk
            # Each word in an earnings call is its own independent bet, but
            # Kalshi groups ~20 of them under one event. Deduping on the event
            # would allow one word per call, so key them per market instead.
            dk = tk if em else ev
            if now - event_cd.get(dk, 0) < EVENT_COOLDOWN:
                print("  EVENT-dedup skip: " + title[:50])
                market_cd[tk] = now
                continue

            side_dir = "YES" if sum(base.flow[tk]) > 0 else "NO"
            prev = event_side.get(dk)
            if prev and prev != side_dir and now - event_cd.get(dk, 0) < SIDE_FLIP_WINDOW:
                print("  SIDE-FLIP skip: " + title[:45])
                market_cd[tk] = now
                continue

            if sent_today >= DAILY_CAP:
                print("  daily cap reached: " + title[:50])
                market_cd[tk] = now
                continue

            signal_c = round(price * 100) if side_dir == "YES" else round((1 - price) * 100)
            entry_c = quote_cents(m, side_dir)
            why = (rules.fast_feed_reason(category, htc)
                   or rules.chase_reason(signal_c, entry_c)
                   or rules.reject_reason(tk, title, side_dir, entry_c, eff_close, now_iso,
                                          prior_event_alerts(con, dk)))
            if not why and side_dir == "YES" and not ALLOW_YES:
                why = "YES side blocked"
            # The side comes from the net flow of the last orders, so it could point against the
            # very order that set the alert off. Over a year those alerts lost 5.2% a bet, CI
            # [-10%, -0%], n=1,703; with the order on the same side +3.3% [-0%, +7%], n=2,975.
            if not why and yes != (side_dir == "YES"):
                why = "the order that set it off went the other way"
            if why:
                print("  RULE skip ({}): {} {}@{}c".format(why, title[:40], side_dir, entry_c))
                market_cd[tk] = now
                continue

            label = (m.get("yes_sub_title") or "Yes") if side_dir == "YES" else (m.get("no_sub_title") or "No")
            link = kalshi_url(series_of(tk), ev)
            print("ALERT {:.0f} {} {}@{}c (trade at {}c)  {}".format(
                score, tk, side_dir, entry_c, signal_c, title[:45]))
            if not dry_run:
                alert_id = con.execute(
                    "INSERT INTO alerts (ts,ticker,event_ticker,title,side,entry_cents,score,"
                    "reasons,link,contracts,close_ts,category,signal_cents) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (now_iso, tk, dk, title, side_dir, entry_c, score, " | ".join(reasons),
                     link, size, eff_close, category, signal_c)).lastrowid
                con.commit()
                notify(*alert_text(m, side_dir, label, entry_c, size, paid, score, hits,
                                   reasons, htc, paper_note(alert_id)), link=link)
            sent_today += 1
            event_cd[dk] = market_cd[tk] = now
            event_side[dk] = side_dir

        safely(desk.quote)
        safely(desk.report)

        if watch_batch:
            metas = {}
            for t, _ in watch_batch:
                if t["ticker"] not in metas:
                    m = feed.get(cli, "/trade-api/v2/markets/" + t["ticker"]).get("market", {})
                    metas[t["ticker"]] = {"title": m.get("title"), "event": m.get("event_ticker"),
                                          "occurrence": m.get("occurrence_datetime"),
                                          "yes_sub": m.get("yes_sub_title")}
            w_title, w_body, w_link = format_watch([(t, metas[t["ticker"]]) for t, _ in watch_batch])
            print("WATCH " + w_title)
            if not dry_run:
                notify(w_title, w_body, w_link)

        if poll % 10 == 1:
            print("poll {}: {} trades on Kalshi, {} in {} markets we follow | tracking {} markets, "
                  "{} waiting for history | {:.1f}s | alerts today {}/{}".format(
                      poll, tape.total, sum(map(len, new.values())), len(new), len(ready),
                      len(waiting), time.time() - now, sent_today, DAILY_CAP))
        if poll % 100 == 0:
            for tk in [k for k, t in last_trade.items() if now - t > IDLE_DROP_SEC]:
                for d in (base.sizes, base.times, base.prices, base.flow, last_trade, waiting):
                    d.pop(tk, None)
                ready.discard(tk)
                never.discard(tk)
            for d, keep in ((market_cd, MARKET_COOLDOWN), (event_cd, SIDE_FLIP_WINDOW)):
                for k in [k for k, t in d.items() if now - t > keep]:
                    del d[k]
                    if d is event_cd:
                        event_side.pop(k, None)
        if once or (max_polls and poll >= max_polls):
            break
        time.sleep(max(1.0, POLL_SEC - (time.time() - now)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--threshold", type=int, default=ALERT_THRESHOLD)
    a = ap.parse_args()
    run(dry_run=a.dry_run, once=a.once, threshold=a.threshold)
