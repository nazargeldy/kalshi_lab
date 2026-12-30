"""
Earnings-call desk (paper money only).

While a company's earnings call is on, people on Kalshi buy YES on words that
have not been said yet, in a hurry and at whatever price is asked. The sellers
on the other side of those trades made money over a year of calls, more so the
later in the call.

So this desk does not chase prices. From minute 20 to minute 75 it leaves up an offer to
sell YES (the same thing as buying NO) 1c below the best offer, and waits for one of
those buyers to take it. The bet is held until Kalshi settles the word. It only does so
while the best bid is at least 15c below the best offer (a tight price is a good price),
on words priced 30-60c, and with at most half of the word's money on words at 61-90c.

This very code, replayed on the real Kalshi quotes of every word of every call, $5 a word
(money made per dollar used, 95% range by call), against the first version (30-60c only,
whatever the gap):
                                    this version          first version
  Nov 2025 - Jul 2026   217 calls   +42%  [+31%, +54%]    +25%  [+17%, +32%]
  Aug - Nov 25, 2026    174 calls   +19%  [ +4%, +34%]     +8%  [ -4%, +20%]
  Nov 26 - Dec 24        27 calls    +2%  [-31%, +35%]     +6%  [-22%, +31%]   looked at once, last
  all but the last      391 calls   +32%  [+23%, +41%]    +19%  [+12%, +26%]   $2,482 used, $804 made
Expect the lower half of those numbers: the 61-90c part was chosen after a look at
August-November, and nobody can replay how other sellers answer our offers.
It is small: since September $10 a word made less in total than $5. Buying NO at the
asking price is no way in: the spread is 29c wide, and it made -1% a bet over the year
(n=661), -35% since September.

A fill only counts when a later YES buyer paid at least 1c MORE than our offer:
Kalshi fills the best price first, so ours would have gone before the one that
buyer took. These series charge no fee on resting orders.
"""
import bisect
import re
import time
from datetime import datetime, timezone

import feed
import rules

SAID = 0.97             # a word trading this high has been said...
NOT_SAID = 0.90         # ...if a minute earlier it was still below this
START_GAP_SEC = 1200    # two such words within 20 minutes: the call is on
NEW_CALL_SEC = 3 * 3600 # two more this long after: the first time was a false alarm (3 of 415 calls)
FROM_MIN, TO_MIN = 20, 75
OFFER_LO, OFFER_HI = 0.30, 0.60       # YES prices we are willing to sell at
HIGH_HI, HIGH_SHARE = 0.90, 0.5       # above that, up to here: at most half of the word's money
MIN_GAP = 0.15          # only while bid and offer are this far apart: a tight price is a good price
TICK = 0.01
REACT_SEC = 2           # an offer only counts once it could really be in the book

SCHEMA = """
CREATE TABLE IF NOT EXISTS call_events (
  event_ticker TEXT PRIMARY KEY, company TEXT, start_ts REAL,
  announced INTEGER DEFAULT 0, reported INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS call_bets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ticker TEXT, event_ticker TEXT,
  company TEXT, word TEXT, side TEXT DEFAULT 'NO', no_cents INTEGER, contracts REAL,
  stake_cents REAL, result TEXT, settled_ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_call_bets_event ON call_bets(event_ticker);
"""


def is_call(ticker):
    return rules.is_earnings_mention(rules.series_of(ticker))


def event_of(ticker):
    return ticker.rsplit("-", 1)[0]


def company_of(title):
    m = re.search(r"will (.+?) say", (title or "").replace("**", ""), re.I)
    return re.sub(r",? (Inc|Corp|Corporation|Company|plc|Ltd)\.?$", "", m.group(1)) if m else ""


def offer_price(bid, ask):
    """Our YES selling price for this quote, or None to stay out."""
    if ask <= 0 or round(ask - bid, 2) < MIN_GAP:
        return None
    x = round(ask - TICK, 2)
    return x if OFFER_LO <= x <= HIGH_HI else None


def dollars(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


class CallDesk:
    """Give it every trade; it notices calls, keeps offers up and books the fills.

    say(title, body, event)   sends a message
    terms(ticker)             (dollars per word, why the paper account would not
                              bet right now or None)
    decisions()               {call_bets id: "bet" or why the account passed}
    """

    def __init__(self, cli, con, say, terms, decisions, clock=time.time):
        self.cli, self.con, self.say = cli, con, say
        self.terms, self.decisions, self.clock = terms, decisions, clock
        con.executescript(SCHEMA)
        con.commit()
        self.last = {}          # word -> its (ts, price) of the last minute and one before
        self.said = set()       # words already said
        self.jumps = {}         # call -> when its words were said, in order
        self.offers = {}        # word -> [the latest offer, the one before it] as (up, down, price)
        self.left = {}          # word -> dollars still to fill
        self.high = {}          # word -> dollars of that which may still go in above OFFER_HI
        self.info = {}          # word -> (company, word as shown on Kalshi)
        # A restart in the middle of a call must not forget it.
        self.start = dict(con.execute(
            "SELECT event_ticker, start_ts FROM call_events WHERE start_ts > ?",
            (clock() - TO_MIN * 60,)))

    # --- is a call on? ----------------------------------------------------------
    def seen(self, ticker, orders):
        """orders: [(ts, yes_price, ...)] of one word, oldest first."""
        if ticker in self.said or not is_call(ticker):
            return
        past = self.last.setdefault(ticker, [])
        for row in orders:
            ts, price = row[0], row[1]
            while len(past) > 1 and past[1][0] <= ts - 60:
                past.pop(0)
            if price >= SAID and past and past[0][0] <= ts - 60 and past[0][1] < NOT_SAID:
                self.said.add(ticker)
                del self.last[ticker]
                self._word_said(event_of(ticker), ts)
                return
            past.append((ts, price))

    def _word_said(self, ev, ts):
        times = self.jumps.setdefault(ev, [])
        bisect.insort(times, ts)        # after a restart they arrive word by word, not in time order
        start = None
        for a, b in zip(times, times[1:]):
            if b - a <= START_GAP_SEC and (start is None or b - start > NEW_CALL_SEC):
                start = b
        known = self.start.get(ev)
        if start is None or start == known or (known and known < start <= known + NEW_CALL_SEC):
            return
        self.start[ev] = start
        if self.clock() - start < TO_MIN * 60:
            self.con.execute(
                "INSERT INTO call_events (event_ticker, start_ts) VALUES (?,?) "
                "ON CONFLICT(event_ticker) DO UPDATE SET start_ts=excluded.start_ts, "
                "announced=CASE WHEN ABS(start_ts-excluded.start_ts)<={0} THEN announced ELSE 0 END, "
                "reported=CASE WHEN ABS(start_ts-excluded.start_ts)<={0} THEN reported ELSE 0 END".format(
                    NEW_CALL_SEC), (ev, start))
            self.con.commit()
            print("CALL on: {} (started {:.0f} min ago)".format(ev, (self.clock() - start) / 60))

    # --- offers -------------------------------------------------------------------
    def fill(self, prints):
        """prints: {word: [(ts, yes_price, contracts, taker_bought_yes, id)]}, every
        single trade since the last poll. Books those that must have hit our offer first."""
        for tk, offers in self.offers.items():
            for ts, price, size, yes, _ in sorted(prints.get(tk, ()), key=lambda r: r[0]):
                if not yes:
                    continue
                for up, down, x in offers:
                    if up + REACT_SEC < ts <= (down or ts) and price >= x + TICK - 1e-9:
                        room = self._room(tk, x)
                        if room < 0.05:
                            break
                        n = min(room / (1 - x), size)
                        self.left[tk] -= n * (1 - x)
                        if x > OFFER_HI:
                            self.high[tk] -= n * (1 - x)
                        self._book(tk, ts, x, n)
                        break

    def _room(self, tk, x):
        return min(self.left[tk], self.high[tk]) if x > OFFER_HI else self.left[tk]

    def _book(self, tk, ts, x, n):
        company, word = self.info[tk]
        self.con.execute(
            "INSERT INTO call_bets (ts,ticker,event_ticker,company,word,no_cents,contracts,stake_cents) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (datetime.fromtimestamp(ts, timezone.utc).isoformat(), tk, event_of(tk), company, word,
             round(100 * (1 - x)), n, 100 * n * (1 - x)))
        self.con.commit()
        print("CALL bet: {} \"{}\" NO at {:.0f}c, ${:.2f}".format(
            company, word, 100 * (1 - x), n * (1 - x)))

    def _take_down(self, tk, now):
        """The offer now up ends here. It is kept a little longer, because trades that
        hit it may only show up in the next poll."""
        offers = self.offers.get(tk)
        if offers and offers[0][1] is None:
            offers[0] = (offers[0][0], now, offers[0][2])

    def quote(self):
        """Re-price every offer from the quotes of this moment."""
        now = self.clock()
        on = [ev for ev, s in self.start.items() if FROM_MIN <= (now - s) / 60 <= TO_MIN]
        for tk, offers in list(self.offers.items()):
            if event_of(tk) not in on:
                self._take_down(tk, now)
            if offers[0][1] and now - offers[0][1] > 300:
                del self.offers[tk]
        for ev in on:
            markets = feed.get(self.cli, "/trade-api/v2/markets",
                               {"event_ticker": ev, "limit": 200}).get("markets", [])
            now = self.clock()
            stake, up = None, []
            for m in markets:
                tk, x = m["ticker"], None
                if (m.get("status") or "").lower() in ("active", "open"):
                    x = offer_price(dollars(m.get("yes_bid_dollars")), dollars(m.get("yes_ask_dollars")))
                if x is not None and tk not in self.left:
                    stake = stake or self.terms(tk)[0]
                    used, high = self.con.execute(
                        "SELECT COALESCE(SUM(stake_cents),0), COALESCE(SUM(CASE WHEN no_cents<? "
                        "THEN stake_cents END),0) FROM call_bets WHERE ticker=?",
                        (round(100 * (1 - OFFER_HI)), tk)).fetchone()
                    self.left[tk] = stake - used / 100.0
                    self.high[tk] = stake * HIGH_SHARE - high / 100.0
                    self.info[tk] = (company_of(m.get("title")) or rules.series_of(tk),
                                     m.get("yes_sub_title") or tk)
                self._take_down(tk, now)
                if x is not None and self._room(tk, x) >= 0.05:
                    self.offers[tk] = [(now, None, x)] + self.offers.get(tk, [])[:1]
                    up.append((x, tk))
            if up:
                self._announce(ev, sorted(up, reverse=True))

    # --- messages: one when offers first go up, one when the call is settled --------
    def _announce(self, ev, up):
        if self.con.execute("SELECT announced FROM call_events WHERE event_ticker=?", (ev,)).fetchone()[0]:
            return
        company = self.info[up[0][1]][0]
        stake, refusal = self.terms(up[0][1])
        self.con.execute("UPDATE call_events SET announced=1, company=? WHERE event_ticker=?", (company, ev))
        self.con.commit()
        self.say(
            "\U0001F4DE {} earnings call is on".format(company),
            "Words not said yet that look overpriced:\n{}\n\n"
            "\U0001F9EA **Paper account:** {}\n"
            "These are waiting offers, moved with the market until the call ends. Buying NO at "
            "the asking price is a different bet: since September it has lost money.".format(
                "\n".join("   \U0001F534 “{}”: offering to buy **NO at {:.0f}¢**".format(
                    self.info[tk][1], 100 * (1 - x)) for x, tk in up),
                "only watching, " + refusal if refusal else "up to ${:.2f} a word".format(stake)), ev)

    def report(self):
        """Once every bet of a call is settled, say how it went."""
        for ev, company, start in self.con.execute(
                "SELECT event_ticker, company, start_ts FROM call_events "
                "WHERE announced=1 AND reported=0").fetchall():
            bets = self.con.execute("SELECT id, word, contracts, stake_cents, result FROM call_bets "
                                    "WHERE event_ticker=? ORDER BY id", (ev,)).fetchall()
            if (self.clock() - start < TO_MIN * 60 + 120
                    or any(b[4] not in ("WIN", "LOSS") for b in bets)):
                continue
            self.con.execute("UPDATE call_events SET reported=1 WHERE event_ticker=?", (ev,))
            self.con.commit()
            took = self.decisions() if bets else {}
            words, total, passed = {}, 0.0, set()
            for i, word, n, stake, result in bets:
                pnl = (100 * n if result == "WIN" else 0) - stake
                w = words.setdefault(word, [result, None])
                if took.get(i, "bet") == "bet":
                    w[1] = (w[1] or 0) + pnl
                    total += pnl
                else:
                    passed.add(took[i])
            lines = ["   {} “{}” {}: {}".format("✅" if r == "WIN" else "❌", w,
                                                "was not said" if r == "WIN" else "was said",
                                                "not bet" if p is None else money(p))
                     for w, (r, p) in words.items()]
            if not bets:
                lines = ["Nobody took the offers."]
            if passed:
                lines.append("\nNot all of it was bet: " + ", ".join(sorted(passed)) + ".")
            self.say("\U0001F4DE {} call: {}".format(company, money(total) if bets else "no bets"),
                     "\n".join(lines), ev)


def money(cents):
    return "{}${:,.2f}".format("-" if cents < 0 else "+", abs(cents) / 100.0)
