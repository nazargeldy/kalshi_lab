# the Palo Alto watch: what counts, when it writes, what it writes, and what happens when things go wrong
import sys, types, sqlite3, os, tempfile, io, contextlib, re
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
for n in ("dotenv", "requests"):
    sys.modules.setdefault(n, types.ModuleType(n))
kc = types.ModuleType("kalshi_client")
kc.KalshiClient = object
sys.modules["kalshi_client"] = kc
import watch, feed, notifier, monitor_kalshi as M
from datetime import datetime, timezone
bad = []
def ok(name, c, x=""):
    print(("PASS " if c else "FAIL ") + name, x if not c else "")
    c or bad.append(name)
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
T0 = 1.8e9
class E(Exception):
    def __init__(s, c):
        s.response = types.SimpleNamespace(status_code=c)
EV = {"KXEARNINGSMENTIONPANW-27FEB17": "What will Palo Alto say during their next earnings call?", "KXPANWREV-27Q2": "Palo Alto Networks revenue in Q2 2027", "KXHACK-27": "Which companies will report a breach?", "KXPANWEARN-Q2": "When will Palo Alto Networks release its Q2 2027 earnings?", "KXCEO-27": "What will the CEO say on TV?"}
def mk(tk, title, ans, created=T0 - 9e5, ask=.60, last=0, vol=0, opens=None, result="", status="active"):
    return dict(ticker=tk, event_ticker=tk.rsplit("-", 1)[0], title=title, yes_sub_title=ans, created_time=iso(created), _c=created, open_time=iso(opens or created), yes_ask_dollars="%.4f" % ask, no_ask_dollars="%.4f" % (1.03 - ask), last_price_dollars="%.4f" % last, volume_fp="%.2f" % vol, result=result, status=status)
CALL = "What will Palo Alto Networks say during their next earnings call?"
class Api:
    def __init__(s, clk, ms):
        s.clk, s.m, s.fail, s.q, s.tr = clk, {m["ticker"]: m for m in ms}, 0, [], []
    def get(s, path, q=None):
        q = q or {}
        s.q.append((path, dict(q)))
        if s.fail:
            s.fail -= 1
            raise E(500)
        if path.startswith(watch.EVENT):
            return {"event": {"title": EV[path[len(watch.EVENT):]]}}
        if path == feed.TRADES:
            return {"trades": [t for t in s.tr if t["ticker"] == q["ticker"]][::-1]}
        ms = [m for m in s.m.values() if m["_c"] <= s.clk.t]
        if "series_ticker" in q:
            ms = [m for m in ms if m["ticker"].split("-")[0] == q["series_ticker"]]
        elif "tickers" in q:
            assert len(q["tickers"].split(",")) <= 100
            ms = [m for m in ms if m["ticker"] in q["tickers"].split(",")]
        else:
            assert q["mve_filter"] == "exclude" and q["max_created_ts"] - q["min_created_ts"] <= 3800, q
            ms = [m for m in ms if q["min_created_ts"] <= m["_c"] <= q["max_created_ts"]]
        o = int(q.get("cursor") or 0)
        return {"markets": ms[o:o + 7], "cursor": str(o + 7) if len(ms) > o + 7 else ""}
def base():
    return [mk("KXEARNINGSMENTIONPANW-27FEB17-XSIA", CALL, "XSIAM", ask=.98, last=.99, vol=56), mk("KXEARNINGSMENTIONPANW-27FEB17-VIRT", CALL, "Virtual Patching", ask=.66, last=.58, vol=518), mk("KXEARNINGSMENTIONPANW-26NOV18-XSIA", CALL, "XSIAM", result="yes", status="finalized"), mk("KXPANWREV-27Q2-3582M", "Will Palo Alto Networks’ total revenue be above $3.582 billion in Q2 2027?", "Above $3.582 billion", ask=.67),
    mk("KXITFWMATCH-26NOV19PANWEI-PAN", "Varvara Panshina wins", "Varvara Panshina"), mk("KXITFWMATCH-26DEC30GOLPANW-PAN", "Golovina vs Panwar", "Yashaswini Panwar"), mk("KXPALOHOME-31DEC26-GT388", "Will Palo Alto, CA home values be above $3.88 million?", "Above $3.88 million")]
def make(ms=None, con=None, clk=None, api=None):
    clk = clk or types.SimpleNamespace(t=T0)
    api = api or Api(clk, ms or base())
    con = con or sqlite3.connect(":memory:")
    sent = []
    box = types.SimpleNamespace(up=True)
    def say(title, body): 
        if box.up:
            sent.append((clk.t, title, body))
        return box.up
    return watch.Watch(api, con, say, lambda ev: M.kalshi_url(ev.split("-")[0], ev), clock=lambda: clk.t), con, clk, api, sent, box
def poll(w, orders=None):
    w.trades(orders or {})
    w.check()
    w.tell()
def later(w, clk, sec):            # the service keeps running: polls (every 10 minutes is enough) until then
    end = clk.t + sec
    while clk.t < end:
        clk.t = min(end, clk.t + 600)
        poll(w)
def order(clk, tk, p, n, yes=True, dt=-5):
    return {tk: [(clk.t + dt, p, n, yes, n * (p if yes else 1 - p))]}
X, V, R = "KXEARNINGSMENTIONPANW-27FEB17-XSIA", "KXEARNINGSMENTIONPANW-27FEB17-VIRT", "KXPANWREV-27Q2-3582M"
# --- first start
w, con, clk, api, sent, box = make()
poll(w)
ok("first start: finds the three open markets, not the settled one", w.tickers == {X, V, R}, w.tickers)
ok("one message: the watch is on, with what is open and the price of YES", len(sent) == 1 and "watch is on" in sent[0][1] and "Open now" in sent[0][2] and "XSIAM 98¢ · Virtual Patching 66¢" in sent[0][2] and "[Palo Alto Networks revenue in Q2 2027](https://kalshi.com/markets/kxpanwrev/kxpanwrev-27q2)" in sent[0][2], sent)
FIRST = sent[0]
for k in range(100):
    clk.t += 30
    poll(w)
ok("nothing happens: no more messages", len(sent) == 1)
ok("Kalshi is asked only every 10 minutes", len(api.q) <= 7 + 2 + 6*3 + 3, len(api.q))
# --- a bet
n = len(sent)
poll(w, order(clk, V, .64, 120))
s = sent[-1]
ok("quiet day: a bet is told in the same poll", len(sent) == n + 1 and s[0] == clk.t)
ok("text: money, side, price paid, move, what it costs now", s[1].endswith("PALO ALTO NETWORKS: 1 bet, $76.80") and "🟢 $76.80 on **YES** at 64¢\nYES price 58¢ → 64¢. To buy now: YES 66¢, NO 37¢" in s[2] and "**Virtual Patching**" in s[2], s)
BET = s
clk.t += 30
poll(w, order(clk, V, .60, 100, yes=False))
clk.t += 30
poll(w, order(clk, V, .60, 50, yes=False))
clk.t += 30
poll(w, order(clk, R, .50, 10))
ok("more bets right after: held back", len(sent) == n + 1)
while clk.t < s[0] + 600:
    poll(w)
    clk.t += 30
poll(w)
s = sent[-1]
ok("...and told together after 10 minutes", len(sent) == n + 2 and "3 bets, $65.00" in s[1] and "🔴 $60.00 on **NO** at 40¢, 2 bets" in s[2] and "YES price 64¢ → 60¢" in s[2] and s[2].index("Virtual") < s[2].index("Above $3.582"), s)
w2, _, clk2, _, sent2, _ = make()
poll(w2)
clk2.t += 700
w2.trades({V: [(clk2.t - 4, .70, 100, True, 66.0)]})
w2.tell()
ok("an order that ate through several prices shows the average paid, and the last price", "on **YES** at 66¢" in sent2[-1][2] and "58¢ → 70¢" in sent2[-1][2], sent2[-1][2])
# --- busy day
n = len(sent)
t = sent[-1][0]
clk.t = t + 601
poll(w, order(clk, V, .7, 1))
ok("4th message of the day: waits an hour", len(sent) == n)
while clk.t < t + 3600 - 30:
    clk.t += 30
    poll(w)
ok("still waiting after 59 minutes", len(sent) == n)
clk.t = t + 3600
poll(w)
ok("told after an hour", len(sent) == n + 1 and " in 50 min" in sent[-1][1], sent[-1][1])
t = clk.t
clk.t += 60
poll(w, order(clk, V, .8, 500))
ok("a $400 bet on a busy day waits", len(sent) == n + 1)
clk.t = t + 899
poll(w)
a = len(sent)
clk.t = t + 901
poll(w)
ok("...but only 15 minutes, and it gets the whale", a == n + 1 and len(sent) == n + 2 and "\U0001F40B" in sent[-1][2])
t = sent[-1][0]
k = len(sent)
clk.t = t + 60
poll(w, order(clk, V, .45, 1))
clk.t = t + 901
poll(w)
ok("a 35c drop is news too: 15 minutes, not an hour", len(sent) == k + 1 and "80¢ → 45¢" in sent[-1][2], sent[-1])
t = sent[-1][0]
clk.t = t + 60
poll(w, order(clk, V, .60, 1))
clk.t = t + 901
poll(w)
ok("a 15c move waits its turn", len(sent) == k + 1)
clk.t = t + 3601
poll(w)
for k in range(1):
    later(w, clk, 3601)
    poll(w, order(clk, V, .8, 1))
n = len(sent)
t = sent[-1][0]
ok("eight messages in 24 hours", sum(x[0] > clk.t - 86400 for x in sent) >= 8, sum(x[0] > clk.t - 86400 for x in sent))
clk.t += 3700
poll(w, order(clk, V, .8, 1))
a = len(sent)
clk.t = t + 7200
poll(w)
ok("from then on every two hours", a == n and len(sent) == n + 1)
later(w, clk, 86401)
poll(w, order(clk, V, .8, 1))
ok("a day later it is quiet again: told at once", sent[-1][0] == clk.t)
told = con.execute("SELECT COUNT(*), SUM(told) FROM watch_bets").fetchone()
ok("every bet told exactly once", told[0] == told[1] == sum(int(re.search(r": (\d+) bet", x[1]).group(1)) for x in sent if " bet" in x[1]), told)
# --- a new market
later(w, clk, 86401)
n = len(sent)
nm = [mk("KXEARNINGSMENTIONPANW-27FEB17-ANTH", CALL, "Anthropic", created=clk.t + 60, opens=clk.t + 60 + 46800, ask=0, status="initialized"), mk("KXHACK-27-PANW", "Will Palo Alto Networks report a breach in 2027?", "Palo Alto Networks", created=clk.t + 70, ask=.05), mk("KXHACK-27-OKTA", "Will Okta report a breach in 2027?", "Okta", created=clk.t + 70)] + [mk("KXNOISE-%d-A" % i, "Will it rain?", "Yes", created=clk.t + 80) for i in range(20)]
api.m.update({m["ticker"]: m for m in nm})
t = clk.t
while len(sent) == n and clk.t < t + 1300:
    clk.t += 30
    poll(w)
s = sent[-1]
ok("new markets are told within 10 minutes, also in a series never seen", "2 new markets" in s[1] and s[0] - t <= 660 and "Anthropic\nOpens in 13 h" in s[2] and "Palo Alto Networks 5¢" in s[2] and "Okta" not in s[2], (s, s[0] - t))
NEW = s
ok("the feed is told to hand over their trades", {"KXEARNINGSMENTIONPANW-27FEB17-ANTH", "KXHACK-27-PANW"} <= w.tickers and "KXHACK-27-OKTA" not in w.tickers)
# --- found late, already traded
later(w, clk, 86401)
tr = [dict(ticker="KXPANWEARN-Q2-A", trade_id=str(i), created_time=iso(clk.t + 100 + i // 2), yes_price_dollars="0.50", count_fp="10", taker_side="yes") for i in range(4)]
api.tr = tr
api.m["KXPANWEARN-Q2-A"] = mk("KXPANWEARN-Q2-A", "Will Palo Alto Networks release Q2 earnings the week ending Feb 26?", "week ending Feb 26", created=clk.t + 60, last=.5, vol=40)
n = len(sent)
t = clk.t
while len(sent) == n and clk.t < t + 1300:
    clk.t += 30
    poll(w)
w.trades({"KXPANWEARN-Q2-A": feed.merge(map(feed.clean, tr))})
clk.t += 1000
poll(w)
poll(w, {"KXNOBODY-1-KNOWS": [(clk.t, .5, 1, True, .5)]})
ok("a bet on a market we do not know cannot block the rest", con.execute("SELECT COUNT(*) FROM watch_bets WHERE told=0").fetchone()[0] == 1 and len(sent) == n + 1)
ok("bets made before we noticed the market are told, once", len(sent) == n + 1 and "1 new market · 2 bets, $20.00" in sent[-1][1], sent[-1])
# --- results
later(w, clk, 86401)
n = len(sent)
[api.m[k].update(result=r, status="determined") for k, r in ((X, "yes"), (V, "no"), ("KXEARNINGSMENTIONPANW-27FEB17-ANTH", "yes"))]
t = clk.t
while len(sent) == n and clk.t < t + 1300:
    clk.t += 30
    poll(w)
s = sent[-1]
ok("results: one message, sorted by YES and NO", "results" in s[1] and "✅ YES: XSIAM, Anthropic\n❌ NO: Virtual Patching" in s[2] and len(sent) == n + 1, s)
RES = s
ok("settled markets are no longer followed", X not in w.tickers and R in w.tickers)
for k in range(60):
    clk.t += 30
    poll(w)
ok("and are not told again", len(sent) == n + 1)
# --- restart, Telegram down, Kalshi down
f = tempfile.mktemp(suffix=".db")
con = sqlite3.connect(f)
w, con, clk, api, sent, box = make(con=con)
poll(w)
clk.t += 30
o = order(clk, V, .64, 120)
w.trades(o)
con.close()
con = sqlite3.connect(f)
n = len(api.q)
w, con, clk, api, sent2, box = make(con=con, clk=clk, api=api)
clk.t += 30
poll(w, o)
clk.t += 700
poll(w)
ok("restart: no second hello, the waiting bet is told, the same trade is not counted twice", len(sent2) == 1 and "1 bet, $76.80" in sent2[0][1], sent2)
ok("restart: known markets are followed at once", w.tickers == {X, V, R})
con.close()
os.remove(f)
w, con, clk, api, sent, box = make()
box.up = False
poll(w)
a = len(sent)
box.up = True
clk.t += 30
poll(w)
b = len(sent)
clk.t += 300
poll(w, order(clk, V, .64, 120))
ok("Telegram down: tried again after 5 minutes, nothing lost", a == b == 0 and len(sent) == 1 and "watch is on" in sent[0][1] and "1 bet" in sent[0][1], sent)
w, con, clk, api, sent, box = make()
poll(w)
clk.t += 600
api.m["KXPANWEARN-Q2-A"] = mk("KXPANWEARN-Q2-A", "Will Palo Alto Networks release Q2 earnings the week ending Feb 26?", "week ending Feb 26", created=clk.t - 100)
api.fail = 1
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    M.safely(w.check)
    M.safely(w.tell)
clk.t += 630
poll(w)
ok("Kalshi down during a check: said in the log, market found at the next one", "Watch.check: E" in buf.getvalue() and "KXPANWEARN-Q2-A" in w.tickers and "1 new market" in sent[-1][1], (buf.getvalue(), sent[-1]))
clk.t += 900
api.fail = 1
w.next_check = clk.t + 99
with contextlib.redirect_stdout(buf):
    poll(w, order(clk, V, .64, 120))
ok("Kalshi down while writing: the bet is told without today's prices", "$76.80 on **YES** at 64¢" in sent[-1][2] and "To buy now" not in sent[-1][2], sent[-1])
class NoTitle(Api):
    def get(s, path, q=None):
        if path.startswith(watch.EVENT):
            raise E(404)
        return Api.get(s, path, q)
clk = types.SimpleNamespace(t=T0)
w, con, clk, api, sent, box = make(clk=clk, api=NoTitle(clk, base()))
poll(w)
ok("no event title to be had: the market's own question is used", len(sent) == 1 and w.tickers == {X, V, R} and "[What will Palo Alto Networks say" in sent[0][2], sent)
w, con, clk, api, sent, box = make()
poll(w)
clk.t += 5 * 3600
api.m["KXPANWEARN-Q2-A"] = mk("KXPANWEARN-Q2-A", "Will Palo Alto Networks release Q2 earnings the week ending Feb 26?", "week ending Feb 26", created=clk.t - 2.5 * 3600)
k = 0
while "KXPANWEARN-Q2-A" not in w.tickers and k < 9:
    poll(w)
    clk.t += 30
    k += 1
ok("after five hours off: catches up an hour per poll", k <= 4, k)
# --- the worst message still fits Telegram, and is valid HTML
ms = [mk("KXEARNINGSMENTIONPANW-27FEB17-W%d" % i, CALL, "Long word number %d & more <x>" % i, ask=.5, last=.4) for i in range(130)] + [mk("KXPANWREV-27Q2-%d" % i, "Will Palo Alto Networks’ total revenue be above?", "Above $%d.582 billion" % i, ask=.67) for i in range(90)]
w, con, clk, api, sent, box = make(ms)
poll(w)
a = sent[-1]
clk.t += 900
big = {}
for i in range(60):
    big["KXEARNINGSMENTIONPANW-27FEB17-W%d" % i] = [(clk.t - j, .3 + j / 100, 5000 + i, j % 2 == 0, 2500.0) for j in range(1, 7)]
api.m.update({m["ticker"]: m for m in [mk("KXPANWEARN-Q2-%d" % i, "Will Palo Alto Networks release Q2 earnings the week ending?", "week ending Feb %d" % i, created=clk.t - 100) for i in range(80)]})
[api.m["KXPANWREV-27Q2-%d" % i].update(result="yes" if i % 2 else "no") for i in range(90)]
poll(w, big)
b = sent[-1]
got = []
notifier._cache["tg"] = ("token", "chat")
notifier.requests = types.SimpleNamespace(post=lambda url, json, timeout: got.append(json["text"]) or types.SimpleNamespace(ok=True))
def html(m):
    assert notifier.notify(m[1], m[2]) is True
    return got[-1]
for name, m in (("hello with 220 markets", a), ("everything at once", b)):
    h = html(m)
    st = []
    good = True
    for close, tag in re.findall(r"<(/?)(b|a)\b[^>]*>", h):
        if close:
            good = good and st and st.pop() == tag
        else:
            st.append(tag)
    ok("{}: {} characters, all tags closed".format(name, len(h)), len(h) <= 4000 and good and not st and "\x00" not in h and "**" not in h, (len(h), st))
ok("...and says what was left out", "more" in a[2] and "other markets" in b[2] and "360 bets" in b[1] and "80 new markets" in b[1], b[1])
w, con, clk, api, sent, box = make([mk("KXPANWREV-27Q2-%d" % i, "Will Palo Alto Networks’ total revenue be above?", "Above $%d billion" % i, ask=.9 - i / 10) for i in (3, 1, 2)])
poll(w)
ok("answers are listed from the highest price down", "Above $1 billion 80¢ · Above $2 billion 70¢ · Above $3 billion 60¢" in sent[0][2], sent[0][2])
w, con, clk, api, sent, box = make(base() + [mk("KXPANW-27Q2-NGS", "Next-Gen Security ARR above $7 billion?", "Above $7 billion")])
poll(w)
ok("one of its own series counts even when the question leaves the name out", "KXPANW-27Q2-NGS" in w.tickers and len(w.tickers) == 4)
ok("prices", [watch.cents(x) for x in (0.4, 0.99999999, 1.0, 15.2, 98.9)] == ["0.4¢", "1¢", "1¢", "15¢", "99¢"], [watch.cents(x) for x in (0.4, 0.99999999, 1.0, 15.2, 98.9)])
# namesakes that Kalshi opens while the watch is running: these go through the name rule
w, con, clk, api, sent, box = make()
poll(w)
for tk, title, answer in (
        ("KXPALOHOME-31JAN27-GT388", "Will Palo Alto, CA home values be above $3.88 million?", "Above $3.88 million"),
        ("KXITFWMATCH-27JAN03PANWEI-PAN", "Will Varvara Panshina win the Panshina vs Wei match?", "Varvara Panshina"),
        ("KXITFWMATCH-27JAN04GOLPANW-PAN", "Will Yashaswini Panwar win the Golovina vs Panwar match?", "Yashaswini Panwar"),
        ("KXDEAL-27-PANW", "Who will buy a security company this year?", "Palo Alto Networks")):
    api.m[tk] = mk(tk, title, answer, created=clk.t + 60)
EV["KXDEAL-27"] = "Who will buy a security company this year?"
later(w, clk, 3600)
ok("new home prices and tennis players are left out, the company is found in any series", w.tickers == {X, V, R, "KXDEAL-27-PANW"} and "home" not in str(sent) and "Pan" not in str(sent[1:]).replace("Palo", ""), (w.tickers, sent[1:]))
print("\n--- how they look ---")
[print(x[1] + "\n" + x[2] + "\n" + "-" * 40) for x in (FIRST, BET, NEW, RES)]
print("FAILED: %s" % bad if bad else "ALL PASS")
