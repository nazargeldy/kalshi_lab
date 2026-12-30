# What happens when things go wrong: dropped connection mid-read, rate limit, unknown series, restart, watch list
import sys, os, types, sqlite3, tempfile, io, contextlib
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
for n in ("requests", "dotenv"):
    sys.modules.setdefault(n, types.ModuleType(n))
sys.modules["requests"].Session = object
kc = types.ModuleType("kalshi_client")
kc.KalshiClient = object
sys.modules["kalshi_client"] = kc
nt = types.ModuleType("notifier")
nt.notify = lambda *a, **k: 1
nt.status = lambda: ""
sys.modules["notifier"] = nt
import feed, monitor_kalshi as M
from datetime import datetime, timezone
ok = lambda name, c, x="": print(("PASS " if c else "FAIL ") + name, x)
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
class E(Exception):
    def __init__(s, c):
        s.response = types.SimpleNamespace(status_code=c)
clk = types.SimpleNamespace(t=1.8e9)
slept = []
feed.time = types.SimpleNamespace(time=lambda: clk.t, sleep=lambda x: slept.append(x))
class Api:
    def __init__(s, tr):
        s.tr, s.fail, s.lookups = tr, [], 0
    def get(s, path, q=None):
        if s.fail:
            c = s.fail.pop(0)
        else:
            c = None
        if c:
            raise E(c)
        if "/series/" in path:
            s.lookups += 1
            k = path.rsplit("/", 1)[1]
            return {"series": {"category": {"KXBAND": "Entertainment"}.get(k, "Economics"), "title": k}}
        if path.endswith("/trades"):
            z = [t for t in s.tr if ("ticker" not in q or t["ticker"] == q["ticker"]) and q.get("min_ts", 0) <= t["_t"] <= min(q.get("max_ts", 9e18), clk.t)][::-1]
            o = int(q.get("cursor") or 0)
            L = 3 if "ticker" not in q else q["limit"]
            return {"trades": z[o:o+L], "cursor": str(o + L) if o + L < len(z) else ""}
        return {"market": {"title": "Will Palo Alto Networks say **AI**?", "event_ticker": "E", "close_time": iso(clk.t + 9e5), "yes_ask_dollars": "0.40", "no_ask_dollars": "0.62"}}
T = lambda i, dt, tk="KXCPI-1", sz=5, side="yes": dict(trade_id="t%d" % i, ticker=tk, created_time=iso(1.8e9 + dt), _t=1.8e9 + dt, yes_price_dollars="0.40", count_fp=str(sz), taker_side=side)
def fresh(tr):
    con = sqlite3.connect(":memory:")
    a = Api(tr)
    return a, con, feed.TradeFeed(a, feed.SeriesFilter(a, con, M.blocked_by_ticker, M.blocked_by_category), start=1.8e9)
clk.t = 1.8e9 + 30
a, con, f = fresh([T(i, i) for i in range(1, 11)])
a.fail = [None, None, 500]
try:
    f.poll()
    bad = False
except E:
    bad = True
got = f.poll()
ok("connection drops halfway: next poll gets everything once", bad and sum(int(o[2]) for o in got["KXCPI-1"]) == 50, len(got["KXCPI-1"]))
clk.t += 30
a.tr += [T(20, 45), T(21, 25)]
got = f.poll()
ok("late trade (25s) and new trade (45s) both arrive, nothing doubles", len(got["KXCPI-1"]) == 2)
a, con, f = fresh([T(1, 1)])
clk.t = 1.8e9 + 30
a.fail = [429, 429]
got = f.poll()
ok("rate limit: waits and carries on", len(got["KXCPI-1"]) == 1 and len(slept) >= 2, slept[-2:])
a, con, f = fresh([T(1, 1, "KXBAND-1"), T(2, 2, "KXBTC-1"), T(3, 3, "KXNEW-1"), T(4, 4, "KXEARNINGSMENTIONNVDA-1")])
got = f.poll()
n1 = a.lookups
f2 = feed.SeriesFilter(a, con, M.blocked_by_ticker, M.blocked_by_category)
ok("film/music and crypto dropped, new series and earnings calls kept", sorted(got) == ["KXEARNINGSMENTIONNVDA-1", "KXNEW-1"], sorted(got))
ok("categories remembered after a restart", f2.status("KXBAND") is False and f2.status("KXNEW") is True and a.lookups == n1)
o = feed.merge([(1.0, .40, 5, False, "a"), (1.0, .42, 7, False, "b"), (1.0, .50, 3, True, "c"), (2.0, .41, 1, False, "d")])
ok("one order = one trade, last price is the worst paid", [(x[1], x[2], x[3]) for x in o] == [(.40, 12, False), (.50, 3, True), (.41, 1, False)] and abs(o[0][4] - (5*.6 + 7*.58)) < 1e-9, o[0])
# whole loop with a watch list switched on, then the daily cap across a restart
db = tempfile.mktemp(suffix=".db")
M.DB = M.paper_trader.DB = db
clk.t = 1.8e9
big = [T(i, i - 40) for i in range(12)] + [T(50, 35, sz=9000, side="no"), T(51, 66, sz=9000, side="no")]
api = Api(big)
M.KalshiClient = lambda: api
sent = []
M.notify = lambda t, b, link=None: sent.append(t) or True
M.time = types.SimpleNamespace(time=lambda: clk.t, sleep=lambda x: setattr(clk, "t", clk.t + x))
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    M.run(max_polls=4)
ok("whole loop runs without trouble", "Error" not in buf.getvalue() and "poll 1:" in buf.getvalue(), buf.getvalue()[-300:])
con = sqlite3.connect(db)
d = datetime.now(timezone.utc).date().isoformat()
con.execute("DELETE FROM alerts")
[con.execute("INSERT INTO alerts (ts, ticker) VALUES (?, 'x')", (d + "T0%d:00:00+00:00" % i,)) for i in range(7)]
con.commit()
ok("daily count survives a restart", M.alerts_since(con, d) == 7)
os.remove(db)
