"""
Company watch: tells the owner what happens to the markets of one company.

On since 2026-12-30 for Palo Alto Networks, at the owner's request: every new market,
every bet, every result. Information only. Nothing here reaches the alerts table or the
paper account, and it does not count toward DAILY_CAP.

A market counts when it is in one of the company's own series, or when its question or
answer names the company. The first version (Oct 22 - Nov 18) looked for the letters PANW
in the ticker: 23 of its 74 messages were about a tennis match, Panshina against Wei
("...PANWEI"). "Palo Alto" alone would add the home prices of the city.

From August to December its markets saw 2,180 orders, half of them under $3. A message
every time would have been 254 on the day of the November call. So news goes out within a
minute while it is quiet and is bundled when it is not (GAPS). This module, replayed on
those orders: every one told, in 222 messages on 41 days, 24 on the busiest, and one every
15 minutes during the November call.
"""
import re
import time

import feed

COMPANY = "PALO ALTO NETWORKS"
NAME = re.compile(r"\bPalo Alto Networks\b|\bPANW\b", re.I)
# Kalshi's own series about it. New markets are also found by name, whatever their series.
SERIES = ("KXEARNINGSMENTIONPANW", "KXPANW", "KXPANWA", "KXPANWREV", "KXPANWEPS",
          "KXPANWEARN", "KXPANW10QK")

CHECK_SEC = 600             # look for new markets and results this often
GAPS = ((3, 10), (8, 60), (10**9, 120))   # fewer than 3 messages in 24 hours: 10 minutes apart...
SOON = 15                   # but never more than 15 for a new market, a result...
BIG_USD, BIG_MOVE = 250, 25 # ...a bet this big, or a price that moved this many cents
RETRY_SEC = 300             # Telegram did not take the message: keep the news, try again
MAX_MARKETS, MAX_ANSWERS = 8, 30          # per message; Telegram allows 4,096 characters

MARKETS, EVENT = "/trade-api/v2/markets", "/trade-api/v2/events/"
SCHEMA = """
CREATE TABLE IF NOT EXISTS watch_markets (
  ticker TEXT PRIMARY KEY, event_ticker TEXT, question TEXT, answer TEXT,
  yes_cents REAL, result TEXT, told INTEGER DEFAULT 0, told_result INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS watch_bets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, ticker TEXT, side TEXT, yes_cents REAL,
  contracts REAL, dollars REAL, told INTEGER DEFAULT 0, UNIQUE (ts, ticker, side)
);
CREATE TABLE IF NOT EXISTS watch_messages (ts REAL);
CREATE TABLE IF NOT EXISTS watch_state (looked_until REAL);
"""


def clean(s):
    """Kalshi marks bold words with **; square brackets would break our links."""
    return " ".join((s or "").replace("**", "").replace("[", "(").replace("]", ")").split())


def number(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def cents(c):
    return "{:.{}f}¢".format(c, 0 if c >= 0.95 else 1)


def usd(x):
    return "${:,.2f}".format(x) if x < 100 else "${:,.0f}".format(x)


def span(sec):
    return "{:.0f} min".format(max(1, sec / 60)) if sec < 5400 else "{:.0f} h".format(sec / 3600)


def count(n, word):
    return "{} {}{}".format(n, word, "" if n == 1 else "s")


def over(m):
    return bool(m.get("result")) or m.get("status") in ("finalized", "settled")


class Watch:
    """On every poll: trades() with the feed's orders, then check(), then tell().

    say(title, body)   sends a message, returns whether it went out
    link(event)        address of the event's page
    """

    def __init__(self, cli, con, say, link, clock=time.time):
        self.cli, self.con, self.say, self.link, self.clock = cli, con, say, link, clock
        con.executescript(SCHEMA)
        con.commit()
        # The feed holds on to this very set, so it is only ever changed in place.
        self.tickers = {t for t, in con.execute("SELECT ticker FROM watch_markets WHERE result IS NULL")}
        self.next_check = self.next_try = 0

    # --- what happens ---------------------------------------------------------------
    def trades(self, orders):
        """orders: {ticker: [(ts, yes_price, contracts, bought_yes, dollars)]}"""
        rows = [(ts, tk, "YES" if yes else "NO", 100 * price, n, paid)
                for tk, v in orders.items() for ts, price, n, yes, paid in v]
        if rows:
            self.con.executemany("INSERT OR IGNORE INTO watch_bets (ts,ticker,side,yes_cents,contracts,"
                                 "dollars) VALUES (?,?,?,?,?,?)", rows)
            self.con.commit()

    def check(self):
        """New markets, by the time Kalshi created them, and results."""
        now = self.clock()
        if now < self.next_check:
            return
        self.next_check = now + CHECK_SEC
        since = self.con.execute("SELECT MAX(looked_until) FROM watch_state").fetchone()[0]
        if since is None:
            for s in SERIES:
                self._add(self._markets({"series_ticker": s}), old=True)
            since = now
        until = min(now, since + 3600)      # Kalshi creates up to 5,000 markets an hour
        self._add(self._markets({"min_created_ts": int(since) - 120, "max_created_ts": int(until) + 1,
                                 "mve_filter": "exclude"}))
        self.con.execute("DELETE FROM watch_state")
        self.con.execute("INSERT INTO watch_state VALUES (?)", (until,))
        self.con.commit()
        if until < now:
            self.next_check = now           # catching up after a stop, an hour per poll

        for m in self._these(self.tickers):
            if over(m):
                self.con.execute("UPDATE watch_markets SET result=? WHERE ticker=?",
                                 (m.get("result") or "void", m["ticker"]))
                self.con.commit()
                self.tickers.discard(m["ticker"])

    def _markets(self, q):
        q = dict(q, limit=1000)
        while True:
            d = feed.get(self.cli, MARKETS, q)
            for m in d.get("markets") or []:
                yield m
            if not d.get("cursor"):
                return
            q["cursor"] = d["cursor"]

    def _these(self, tickers):
        tickers = sorted(tickers)
        for i in range(0, len(tickers), 100):
            for m in self._markets({"tickers": ",".join(tickers[i:i + 100])}):
                yield m

    def _add(self, markets, old=False):
        """Take in the open markets that name the company. Unless they are old news, with the
        bets made before we noticed them."""
        for m in markets:
            tk, ev = m["ticker"], m.get("event_ticker") or m["ticker"]
            answer = clean(m.get("yes_sub_title")) or clean(m.get("title"))
            if (over(m) or not (feed.series_of(tk) in SERIES
                                or NAME.search(clean(m.get("title")) + " | " + answer))
                    or self.con.execute("SELECT 1 FROM watch_markets WHERE ticker=?", (tk,)).fetchone()):
                continue
            self.con.execute(
                "INSERT INTO watch_markets (ticker,event_ticker,question,answer,yes_cents) VALUES (?,?,?,?,?)",
                (tk, ev, self._question(ev) or clean(m.get("title")), answer,
                 100 * number(m.get("last_price_dollars")) or None))
            self.con.commit()
            self.tickers.add(tk)
            if number(m.get("volume_fp")) and not old:
                past = feed.get(self.cli, feed.TRADES, {"ticker": tk, "limit": feed.HISTORY})
                self.trades({tk: feed.merge(c for c in map(feed.clean, past.get("trades") or []) if c)})

    def _question(self, ev):
        known = self.con.execute("SELECT question FROM watch_markets WHERE event_ticker=?", (ev,)).fetchone()
        if known:
            return known[0]
        try:
            return clean((feed.get(self.cli, EVENT + ev).get("event") or {}).get("title"))
        except Exception:
            return ""

    # --- telling it -------------------------------------------------------------------
    def tell(self):
        """Send what has not been told yet, if enough time has passed since the last message."""
        now = self.clock()
        info = {r[0]: r[1:] for r in self.con.execute(
            "SELECT ticker, event_ticker, question, answer, yes_cents, result, told, told_result "
            "FROM watch_markets ORDER BY rowid")}
        new = [tk for tk, r in info.items() if not r[5]]
        done = [tk for tk, r in info.items() if r[4] and not r[6]]
        bets = self.con.execute("SELECT ticker, ts, side, yes_cents, contracts, dollars, id "
                                "FROM watch_bets WHERE told=0 AND ticker IN (SELECT ticker FROM watch_markets) "
                                "ORDER BY ts, id").fetchall()
        if not (new or done or bets) or now < self.next_try:
            return
        sent = [t for t, in self.con.execute("SELECT ts FROM watch_messages")]
        today = sum(t > now - 86400 for t in sent)
        wait = next(gap for n, gap in GAPS if today < n)
        last = {b[0]: b[3] for b in bets}
        if (new or done or any(b[5] >= BIG_USD for b in bets)
                or any(info[tk][3] and abs(p - info[tk][3]) >= BIG_MOVE for tk, p in last.items())):
            wait = min(wait, SOON)
        if sent and now - max(sent) < 60 * wait:
            return

        quotes = {}
        try:
            quotes = {m["ticker"]: m for m in self._these(set(new) | {b[0] for b in bets})}
        except Exception as e:              # the news matters more than today's prices
            print("watch: no quotes: " + str(e)[:80])
        titles, parts = [], []
        if new:
            titles.append("watch is on" if not sent else count(len(new), "new market"))
            parts.append(self._new(new, info, quotes, now))
        if bets:
            late = now - bets[0][1]
            titles.append("{}, {}{}".format(count(len(bets), "bet"), usd(sum(b[5] for b in bets)),
                                            " in " + span(late) if late > 600 else ""))
            parts.append(self._bets(bets, info, quotes))
        if done:
            titles.append("results")
            parts.append(self._results(done, info))
        if not sent:
            parts.insert(0, "You get a message when Kalshi opens a new market on them, when somebody bets, "
                            "and when a market is decided. Quiet days: within a minute. Busy days: "
                            "bundled.\n\n**Open now** (price of YES):")
        if not self.say("\U0001F7E7\U0001F7E7 {}: {}".format(COMPANY, " · ".join(titles)), "\n\n".join(parts)):
            self.next_try = now + RETRY_SEC
            return
        self.con.executemany("UPDATE watch_markets SET told=1 WHERE ticker=?", [(tk,) for tk in new])
        self.con.executemany("UPDATE watch_markets SET told_result=1 WHERE ticker=?", [(tk,) for tk in done])
        self.con.executemany("UPDATE watch_markets SET yes_cents=? WHERE ticker=?", [(p, tk) for tk, p in last.items()])
        self.con.executemany("UPDATE watch_bets SET told=1 WHERE id=?", [(b[6],) for b in bets])
        self.con.execute("INSERT INTO watch_messages VALUES (?)", (now,))
        self.con.commit()

    def _by_question(self, tickers, info, lines_of):
        """Each question once, as a link, with lines_of(its markets) below it."""
        events = {}
        for tk in tickers:
            events.setdefault(info[tk][0], []).append(tk)
        return "\n\n".join("**[{}]({})**\n{}".format(info[tks[0]][1], self.link(ev), "\n".join(lines_of(tks)))
                           for ev, tks in events.items())

    def _new(self, new, info, quotes, now):
        def lines(tks):
            ask = {tk: 100 * number(quotes.get(tk, {}).get("yes_ask_dollars")) for tk in tks}
            out = [info[tk][2] + (" " + cents(ask[tk]) if 0 < ask[tk] < 100 else "")
                   for tk in sorted(tks, key=ask.get, reverse=True)[:MAX_ANSWERS]]
            if len(tks) > MAX_ANSWERS:
                out.append("{} more".format(len(tks) - MAX_ANSWERS))
            opens = [feed.parse_ts(quotes[tk]["open_time"]) for tk in tks if quotes.get(tk, {}).get("open_time")]
            return ([" · ".join(out)]
                    + (["Opens in " + span(min(opens) - now)] if opens and min(opens) > now else []))
        return self._by_question(new[:4 * MAX_ANSWERS], info, lines)

    def _bets(self, bets, info, quotes):
        by = {}
        for b in bets:
            by.setdefault(b[0], []).append(b)
        order = sorted(by, key=lambda tk: -sum(b[5] for b in by[tk]))

        def lines(tks):
            out = []
            for tk in tks:
                out.append("**{}**".format(info[tk][2]))
                for side, icon in (("YES", "\U0001F7E2"), ("NO", "\U0001F534")):
                    v = [b for b in by[tk] if b[2] == side]
                    if v:
                        paid = [cents(p) for p in sorted(100 * b[5] / b[4] for b in v)]
                        out.append("{} {} on **{}** at {}{}{}".format(
                            icon, usd(sum(b[5] for b in v)), side,
                            paid[0] if paid[0] == paid[-1] else paid[0] + " to " + paid[-1],
                            ", {} bets".format(len(v)) if len(v) > 1 else "",
                            "  \U0001F40B" if any(b[5] >= BIG_USD for b in v) else ""))
                was, now = info[tk][3], by[tk][-1][3]
                price = "YES price " + (cents(was) + " → " if was and abs(was - now) >= 1 else "") + cents(now)
                asks = [(s, 100 * number(quotes.get(tk, {}).get(s.lower() + "_ask_dollars"))) for s in ("YES", "NO")]
                asks = ", ".join(s + " " + cents(a) for s, a in asks if 0 < a < 100)
                out.append(price + (". To buy now: " + asks if asks else ""))
            return out
        text = self._by_question(order[:MAX_MARKETS], info, lines)
        rest = order[MAX_MARKETS:]
        if rest:
            text += "\n\n{} more on {}".format(
                usd(sum(b[5] for tk in rest for b in by[tk])), count(len(rest), "other market"))
        return text

    def _results(self, done, info):
        def lines(tks):
            groups = {}
            for tk in tks:
                groups.setdefault(info[tk][4], []).append(info[tk][2])
            return ["{}: {}{}".format(
                {"yes": "✅ YES", "no": "❌ NO"}.get(r, r), ", ".join(groups[r][:MAX_ANSWERS]),
                " and {} more".format(len(groups[r]) - MAX_ANSWERS) if len(groups[r]) > MAX_ANSWERS else "")
                for r in sorted(groups, reverse=True)]
        return self._by_question(done, info, lines)
