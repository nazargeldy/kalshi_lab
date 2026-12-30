# the whole live loop with the watch in it: a followed series, a blocked one, a tennis match, and a real alert next to them
import sys, os, types, sqlite3, tempfile, io, contextlib
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
for n in ("requests", "dotenv"):
    sys.modules.setdefault(n, types.ModuleType(n))
sys.modules["requests"].Session = object
kc = types.ModuleType("kalshi_client")
kc.KalshiClient = object
sys.modules["kalshi_client"] = kc
import feed, watch, monitor_kalshi as M
from datetime import datetime, timezone
bad = []
def ok(name, c, x=""):
    print(("PASS " if c else "FAIL ") + name, x if not c else "")
    c or bad.append(name)
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
T0 = float(int(__import__("time").time()))
clk = types.SimpleNamespace(t=T0)
CAT = {"KXPANWREV": ("Financials", "Palo Alto Networks total revenue"), "KXTVSAY": ("Mentions", "What will be said on TV"), "KXITFWMATCH": ("Sports", "Tennis"), "KXCPI": ("Economics", "CPI")}
MK = {"KXPANWREV-27Q2-A": ("Will Palo Alto Networks’ revenue be above $3.5 billion?", "Above $3.5 billion"), "KXTVSAY-27-P": ("Will the anchor say Palo Alto Networks?", "Palo Alto Networks"), "KXITFWMATCH-26NOV19PANWEI-P": ("Varvara Panshina wins", "Panshina"), "KXCPI-27JAN-A": ("Will CPI rise?", "Yes")}
def market(k):
    return dict(ticker=k, event_ticker=k.rsplit("-", 1)[0], title=MK[k][0], yes_sub_title=MK[k][1], status="active", result="", close_time=iso(T0 + 9e5), open_time=iso(T0 - 9e5), yes_ask_dollars="0.40", no_ask_dollars="0.62", last_price_dollars="0.40", volume_fp="0")
class Api:
    tr = []
    def get(s, path, q=None):
        q = q or {}
        if path.endswith("/trades"):
            z = [t for t in s.tr if ("ticker" not in q or t["ticker"] == q["ticker"]) and q.get("min_ts", 0) <= t["_t"] <= min(q.get("max_ts", 9e18), clk.t)][::-1]
            return {"trades": z, "cursor": ""}
        if "/series/" in path:
            c = CAT[path.rsplit("/", 1)[1]]
            return {"series": {"category": c[0], "title": c[1]}}
        if "/events/" in path:
            return {"event": {"title": "Event " + path.rsplit("/", 1)[1]}}
        if path == watch.MARKETS:
            if "series_ticker" in q:
                return {"markets": [market(k) for k in MK if k.split("-")[0] == q["series_ticker"]]}
            if "tickers" in q:
                return {"markets": [market(k) for k in MK if k in q["tickers"].split(",")]}
            return {"markets": [market(k) for k in MK] if q["min_created_ts"] <= T0 - 60 else []}          # all of them were created a minute ago
        return {"market": market(path.rsplit("/", 1)[1])}
n = [0]
def T(dt, tk, sz=5, side="yes", p=.40):
    n[0] += 1
    return dict(trade_id="t%d" % n[0], ticker=tk, created_time=iso(T0 + dt), _t=T0 + dt, yes_price_dollars="%.2f" % p, count_fp=str(sz), taker_side=side)
api = Api()
api.tr = sorted([T(i * 3 + 55, "KXCPI-27JAN-A", side="no", p=.57 - i / 100) for i in range(12)] + [T(35, "KXPANWREV-27Q2-A", 100), T(36, "KXTVSAY-27-P", 200, "no"), T(37, "KXITFWMATCH-26NOV19PANWEI-P", 999), T(95, "KXCPI-27JAN-A", 9000, "no"), T(700, "KXTVSAY-27-P", 10)], key=lambda t: t["_t"])
db = tempfile.mktemp(suffix=".db")
M.DB = M.paper_trader.DB = db
M.KalshiClient = lambda: api
sent = []
M.send_notification = lambda t, b, url=None, color=None: sent.append((clk.t - T0, t, b)) or True
M.time = types.SimpleNamespace(time=lambda: clk.t, sleep=lambda x: setattr(clk, "t", clk.t + x))
feed.time = M.time
W_ = watch.Watch.__init__
def init(self, *a, **k):
    W_(self, *a, clock=lambda: clk.t)
watch.Watch.__init__ = init
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    M.run(max_polls=30)
log = buf.getvalue()
w = [s for s in sent if "PALO ALTO" in s[1]]
a = [s for s in sent if "PALO ALTO" not in s[1]]
con = sqlite3.connect(db)
ok("hello on the first poll", w and w[0][0] < 5 and "watch is on" in w[0][1], w[:1])
ok("bets told, also from a series the alerts never read", any("2 bets, $160" in s[1] for s in w), [s[1] for s in w])
ok("later bet in that blocked series still arrives", con.execute("SELECT COUNT(*) FROM watch_bets WHERE ticker='KXTVSAY-27-P'").fetchone()[0] == 2)
ok("no tennis anywhere", "Panshina" not in log and "PANWEI" not in str(sent))
ok("the normal alert went out as before", len(a) == 1 and "CPI" in a[0][1], a)
al = con.execute("SELECT ticker FROM alerts").fetchall()
ok("the watch leaves the alerts table and the paper account alone", al == [("KXCPI-27JAN-A",)] and all(not x for x in con.execute("SELECT ticker FROM alerts WHERE ticker LIKE '%PANW%' OR ticker LIKE 'KXTV%'")), al)
ok("nothing went wrong on the way", "Error" not in log and "Exception" not in log, log[-600:])
con.close()
os.remove(db)
buf = io.StringIO()
sent.clear()
M.DB = M.paper_trader.DB = db
with contextlib.redirect_stdout(buf):
    M.run(dry_run=True, max_polls=1)
ok("a dry run sends nothing and leaves no trace of the watch in the database", not sent and "watch is on" in buf.getvalue() and not sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE name LIKE 'watch%'").fetchall())
os.remove(db)
print("FAILED: %s" % bad if bad else "ALL PASS")
