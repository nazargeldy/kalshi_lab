"""
Whole-market trade feed for the live monitor.

Until 2026-12-24 every poll asked for "the latest 200 trades". Kalshi prints
10,000-14,000 trades a minute, so 200 trades was ~1.4 seconds out of every 30:
the monitor saw roughly 3% of the market. Its baselines ("8x normal size",
"10x frequency spike") were built from random scraps. Replaying 9,000 markets
both ways: the full feed raised a NO signal in 1,063 of them, the keyhole feed
in 55, and only 13 of those 55 matched a real signal. The strategy that was
backtested was never the one that ran.

Now each poll pages through every trade since the previous poll (2-3 seconds of
work for 30 seconds of market), drops the series we never trade, and gives each
market its real recent history before its first trade is scored.
"""
import re
import time
from datetime import datetime

PAGE = 1000
MAX_PAGES = 60            # ~4 minutes of a busy market; more means we fell behind
OVERLAP_SEC = 10          # re-read a little so late-arriving prints are not lost
MAX_GAP_SEC = 900         # after an outage, resume from at most this far back
HISTORY = 1000            # trades loaded per market; the longest baseline is 400 orders
HISTORY_PER_POLL = 40     # history requests per poll, biggest new trades first
LOOKUPS_PER_POLL = 40     # category lookups for series never seen before

TRADES = "/trade-api/v2/markets/trades"
_FRAC = re.compile(r"\.(\d+)")


def series_of(ticker):
    return (ticker or "").split("-", 1)[0]


def parse_ts(s):
    """Kalshi trims trailing zeros from fractional seconds; Python 3.8 only
    accepts 3 or 6 digits, so pad before parsing. Returns epoch seconds."""
    s = _FRAC.sub(lambda m: "." + (m.group(1) + "000000")[:6], s.replace("Z", "+00:00"), 1)
    return datetime.fromisoformat(s).timestamp()


def get(cli, path, params=None, tries=6):
    """GET that waits out the API's request budget instead of failing the poll."""
    for i in range(tries):
        try:
            return cli.get(path, params)
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code != 429 or i == tries - 1:
                raise
            time.sleep(1.0 + 0.5 * i)


def clean(t):
    """(ts, yes_price, size, taker_is_yes, trade_id), or None if unusable."""
    try:
        size = float(t.get("count_fp") or 0)
        price = float(t.get("yes_price_dollars") or 0)
        ts = parse_ts(t["created_time"])
    except (TypeError, ValueError, KeyError):
        return None
    if size <= 0 or not 0 < price < 1:
        return None
    return ts, price, size, t.get("taker_side") == "yes", t.get("trade_id")


def by_market(trades):
    out = {}
    for t in trades:
        c = clean(t)
        if c:
            out.setdefault(t["ticker"], []).append(c)
    return out


def merge(fills):
    """[(ts, price, contracts, taker_is_yes, dollars)] with one row per ORDER.

    An order that eats through the book is printed as many trades sharing one
    timestamp (36% of all trades), listed in no fixed order. Counted one by one
    they hid the size of the order, faked a burst of activity, and made the score
    depend on the luck of the listing. Replayed over a year, whole orders give
    under half the alerts (1,513 against 3,533) with the same result per bet.
    `price` is the last, worst price the order paid."""
    out = []
    for ts, price, size, yes, _ in sorted(
            fills, key=lambda c: (c[0], c[1] if c[3] else -c[1], c[2])):
        paid = size * (price if yes else 1 - price)
        if out and out[-1][0] == ts and out[-1][3] == yes:
            size, paid = size + out[-1][2], paid + out[-1][4]
            out.pop()
        out.append((ts, price, size, yes, paid))
    return out


class SeriesFilter:
    """Which series we follow. Ticker rules first, then Kalshi's own category.
    Categories are remembered in the database, so a restart costs nothing."""

    def __init__(self, cli, con, blocked_by_ticker, blocked_by_category):
        self.cli, self.con = cli, con
        self.by_ticker, self.by_category = blocked_by_ticker, blocked_by_category
        con.execute("CREATE TABLE IF NOT EXISTS series_meta "
                    "(series TEXT PRIMARY KEY, category TEXT, title TEXT)")
        con.commit()
        self.meta = {s: (c, t) for s, c, t in
                     con.execute("SELECT series, category, title FROM series_meta")}
        self.ok = {}

    def status(self, series):
        """True = follow, False = never, None = category not known yet."""
        v = self.ok.get(series)
        if v is not None:
            return v
        if self.by_ticker(series):
            v = False
        elif series in self.meta:
            v = not self.by_category(series, *self.meta[series])
        else:
            return None
        self.ok[series] = v
        return v

    def category(self, series):
        return self.meta.get(series, (None, None))[0]

    def learn(self, unknown):
        for s in sorted(unknown)[:LOOKUPS_PER_POLL]:
            try:
                d = get(self.cli, "/trade-api/v2/series/" + s).get("series", {})
            except Exception as e:
                if getattr(getattr(e, "response", None), "status_code", None) != 404:
                    break          # API trouble: ask again next poll
                d = {}
            self.meta[s] = (d.get("category"), d.get("title"))
            self.con.execute("INSERT OR REPLACE INTO series_meta VALUES (?,?,?)",
                             (s,) + self.meta[s])
        self.con.commit()


class TradeFeed:
    def __init__(self, cli, series, start=None, wanted=()):
        self.cli, self.series = cli, series
        self.wanted = wanted       # markets to hand over whatever the series filter says (watch.py)
        self.watched = {}          # their orders in the latest poll
        self.since = start or time.time() - 60
        self.seen = set()          # trade ids inside the previous window
        self.fresh = set()         # trade ids handed over by the latest poll
        self.prints = {}           # the latest poll again, one row per trade (calls.py)
        self.total = self.pages = 0
        self.complete = True

    def poll(self):
        """{ticker: [orders, oldest first]} for every followed market that traded
        since the last poll. If a request fails the exception propagates
        and `since` stays put, so the next poll re-reads the same stretch."""
        until = time.time()
        since = max(self.since - OVERLAP_SEC, until - MAX_GAP_SEC)
        kept, held, watched, ids = [], [], [], set()
        cursor, total, pages = None, 0, 0
        while pages < MAX_PAGES:
            q = {"limit": PAGE, "min_ts": int(since), "max_ts": int(until) + 1}
            if cursor:
                q["cursor"] = cursor
            d = get(self.cli, TRADES, q)
            pages += 1
            for t in d.get("trades", []):
                total += 1
                st = self.series.status(series_of(t.get("ticker")))
                if st is False and t.get("ticker") not in self.wanted:
                    continue
                ids.add(t.get("trade_id"))
                if t.get("trade_id") in self.seen:
                    continue
                if t.get("ticker") in self.wanted:
                    watched.append(t)
                if st is not False:
                    (kept if st else held).append(t)
            cursor = d.get("cursor")
            if not cursor:
                break
        if held:
            self.series.learn({series_of(t["ticker"]) for t in held})
            kept += [t for t in held if self.series.status(series_of(t["ticker"]))]

        self.fresh = {t.get("trade_id") for t in kept}
        self.prints = by_market(kept)
        self.watched = {tk: merge(v) for tk, v in by_market(watched).items()}
        self.since, self.seen = until, ids
        self.total, self.pages, self.complete = total, pages, not cursor
        return {tk: merge(v) for tk, v in self.prints.items()}

    def history(self, ticker):
        """The market's orders before the ones the latest poll handed over, oldest
        first. Anything newer belongs to the next poll and would otherwise be
        counted twice."""
        d = get(self.cli, TRADES, {"ticker": ticker, "limit": HISTORY})
        return merge(c for c in map(clean, d.get("trades", []))
                     if c and c[4] not in self.fresh and c[0] <= self.since)
