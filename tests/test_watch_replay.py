# the real module on every real Palo Alto trade since August, second by second as the service would have seen it
import sys, os, json, gzip, types, sqlite3, collections, time, io, contextlib
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
for n in ("dotenv", "requests"):
    sys.modules.setdefault(n, types.ModuleType(n))
import os, watch, feed
watch.BIG_MOVE = int(os.environ.get('MOVE', watch.BIG_MOVE))
M, T = json.load(gzip.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "palo_alto_trades.json.gz"), "rt"))
P = feed.parse_ts
C = {k: P(m["created_time"]) for k, m in M.items()}
S = {k: P(m["settlement_ts"]) if m.get("settlement_ts") else 9e18 for k, m in M.items()}
T = sorted(((c, t["ticker"]) for t in T for c in [feed.clean(t)] if c), key=lambda x: x[0][0])
start = min(C.values()) - 86400
end = P("2026-12-30T03:00:00Z")
clk = types.SimpleNamespace(t=start)
asked = collections.Counter()
price = {}
class Api:
    def get(s, path, q=None):
        q = q or {}
        if path.startswith(watch.EVENT):
            asked["event"] += 1
            return {"event": {"title": next(m["title"] for m in M.values() if m["event_ticker"] == path[len(watch.EVENT):])}}
        if path == feed.TRADES:
            asked["history"] += 1
            return {"trades": []}
        asked["tickers" if "tickers" in q else "created" if "min_created_ts" in q else "series"] += 1
        ks = [k for k in M if C[k] <= clk.t]
        if "series_ticker" in q:
            ks = [k for k in ks if k.split("-")[0] == q["series_ticker"]]
        elif "tickers" in q:
            z = set(q["tickers"].split(","))
            ks = [k for k in ks if k in z]
        else:
            ks = [k for k in ks if q["min_created_ts"] <= C[k] <= q["max_created_ts"]]
        return {"markets": [dict(M[k], result=M[k]["result"] if S[k] <= clk.t else "", status="finalized" if S[k] <= clk.t else "active", volume_fp="0", yes_ask_dollars="%.2f" % min(.99, price.get(k, .5) + .02), no_ask_dollars="%.2f" % min(.99, 1.02 - price.get(k, .5))) for k in ks]}
sent = []
con = sqlite3.connect(":memory:")
w = watch.Watch(Api(), con, lambda a, b: sent.append((clk.t, a, b)) or True, lambda ev: "https://kalshi.com/markets/" + ev.split("-")[0].lower() + "/" + ev.lower(), clock=lambda: clk.t)
i = 0
r0 = time.time()
fed = 0
while clk.t < end:
    v = {}
    while i < len(T) and T[i][0][0] <= clk.t:
        if T[i][1] in w.tickers:
            v.setdefault(T[i][1], []).append(T[i][0])
            price[T[i][1]] = T[i][0][1]
        else:
            asked["trade before the market was known"] += 1
        i += 1
    o = {k: feed.merge(x) for k, x in v.items()}
    fed += sum(map(len, o.values()))
    w.trades(o)
    w.check()
    w.tell()
    # nothing can happen in between: jump over quiet stretches in 10-minute steps
    waiting = con.execute("SELECT COUNT(*) FROM watch_bets WHERE told=0").fetchone()[0]
    nxt = T[i][0][0] if i < len(T) else end
    clk.t += 30 if waiting or v or nxt - clk.t < 600 else 570
day = collections.Counter(time.strftime("%b %d", time.gmtime(t - 5 * 3600)) for t, *_ in sent)
told = con.execute("SELECT COUNT(*), SUM(told), SUM(dollars) FROM watch_bets").fetchone()
print("replayed in {:.0f}s | messages {} on {} days | busiest {} | bets fed {} told {} | ${:,.0f} | requests {}".format(time.time() - r0, len(sent), len(day), day.most_common(6), fed, told[1], told[2], dict(asked)))
assert fed == told[0] == told[1]
call = lambda d: [round((t - P(d + "T21:30:00Z")) / 60) for t, *_ in sent if P(d + "T21:00:00Z") <= t <= P(d + "T23:59:00Z")]
print("BIG_MOVE", watch.BIG_MOVE, "| minutes after 21:30 UTC with a message: Sep 1", call("2026-09-01"), "| Nov 18", call("2026-11-18"))
if os.environ.get("SHORT"):
    sys.exit()
print("since Dec 8:", {k: v for k, v in day.items() if k.startswith("Dec")})
mx = max(sent, key=lambda x: len(x[2]))
print("longest message", len(mx[2]), "characters")
pick = [next(x for x in sent if "new market" in x[1]), next(x for x in sent if "results" in x[1]), max((x for x in sent if "Nov 18" == time.strftime("%b %d", time.gmtime(x[0] - 5 * 3600))), key=lambda x: len(x[2])), [x for x in sent if "KXPANWEARN" in x[2].upper()][-1]]
for t, a, b in pick:
    print("\n=====", time.strftime("%b %d %H:%M UTC", time.gmtime(t)))
    print(a)
    print(b)
