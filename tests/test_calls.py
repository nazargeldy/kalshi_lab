# things going wrong at the call desk: API down, restart mid-call, word said, partial fills, false alarm, messages, late prints
import sys, os, types, sqlite3, tempfile, io, contextlib
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import calls, feed
ok = lambda name, c, x="": print(("PASS " if c else "FAIL ") + name, x)
EV = "KXEARNINGSMENTIONMU-27JAN15"
W = lambda w: EV + "-" + w
S = 1.8e9
class E(Exception):
    def __init__(s, c):
        s.response = types.SimpleNamespace(status_code=c)
class Api:
    def __init__(s):
        s.m, s.fail, s.n = {}, 0, 0
    def set(s, w, bid, ask, status="active"):
        s.m[w] = dict(ticker=W(w), title="What will Micron Technology, Inc. say during their next earnings call?", yes_sub_title=w.title(), status=status, yes_bid_dollars="%.4f" % bid, yes_ask_dollars="%.4f" % ask)
    def get(s, path, q=None):
        s.n += 1
        if s.fail:
            s.fail -= 1
            raise E(500)
        assert q["event_ticker"] == EV
        return {"markets": list(s.m.values())}
def desk(con=None, api=None, terms=(5.0, None), dec=None, t=S):
    con = con or sqlite3.connect(":memory:")
    clk = types.SimpleNamespace(t=t)
    api = api or Api()
    said = []
    d = calls.CallDesk(api, con, lambda *a: said.append(a), lambda tk: terms, dec or (lambda: {}), clock=lambda: clk.t)
    return d, con, api, clk, said
def quiet(f, *a):
    with contextlib.redirect_stdout(io.StringIO()):
        return f(*a)
def go(d, clk, s=S):                                     # two words get said: the call is on
    for w, t in (("ALPHA", s - 300), ("BETA", s)):
        quiet(d.seen, W(w), [(t - 4000, .5), (t - 100, .6), (t, .98)])
bets = lambda con: con.execute("SELECT ticker, no_cents, ROUND(contracts,2), ROUND(stake_cents,1) FROM call_bets").fetchall()
# start and window
d, con, api, clk, said = desk()
go(d, clk)
ok("two words said within 20 min: call is on", d.start == {EV: S})
api.set("GAMMA", .40, .56)
clk.t = S + 19*60
d.quote()
n0 = len(d.offers)
clk.t = S + 20*60 + 1
quiet(d.quote)
ok("no offers before minute 20, offers after", n0 == 0 and list(d.offers) == [W("GAMMA")] and d.offers[W("GAMMA")][0][2] == .55, d.offers)
ok("one message when offers go up", len(said) == 1 and "Micron Technology earnings call is on" in said[0][0] and "NO at 45¢" in said[0][1] and "$5.00 a word" in said[0][1], said[0][:1])
print("      ", said[0][1].replace("\n", " / "))
T0 = clk.t
P = lambda w, dt, p, n, yes=True: {W(w): [(T0 + dt, p, n, yes, "x")]}
clk.t = T0 + 30
[quiet(d.fill, P("GAMMA", dt, p, n, y)) for dt, p, n, y in ((1, .60, 50, True), (10, .55, 50, True), (11, .60, 50, False), (12, .54, 50, True))]
ok("not filled: too early, same price, a NO buyer, a cheaper trade", bets(con) == [])
quiet(d.fill, P("GAMMA", 15, .56, 4))
quiet(d.fill, P("GAMMA", 20, .60, 100))
b = bets(con)
ok("filled in two pieces at OUR price, never above $5", [x[1] for x in b] == [45, 45] and b[0][2] == 4 and abs(sum(x[3] for x in b) - 500) < .2, b)
quiet(d.fill, P("GAMMA", 25, .60, 100))
ok("nothing more once $5 is used", len(bets(con)) == 2)
# late print for the previous offer, and re-pricing
d, con, api, clk, said = desk()
go(d, clk)
api.set("GAMMA", .40, .56)
clk.t = T0
quiet(d.quote)
clk.t = T0 + 30
api.set("GAMMA", .30, .46)
quiet(d.quote)
clk.t = T0 + 60
quiet(d.fill, P("GAMMA", 28, .60, 3))
quiet(d.fill, P("GAMMA", 40, .50, 3))
ok("late print fills the offer that was up at the time", [x[1] for x in bets(con)] == [45, 55], bets(con))
# word said -> market closes -> no offer; call over -> all down
api.set("GAMMA", .40, .56, "closed")
clk.t = T0 + 90
quiet(d.quote)
clk.t = T0 + 120
quiet(d.fill, P("GAMMA", 110, .60, 9))
ok("no fills once the market closed", len(bets(con)) == 2)
api.set("GAMMA", .40, .56)
clk.t = S + 74*60
quiet(d.quote)
clk.t = S + 76*60
d.quote()
clk.t += 60
quiet(d.fill, {W("GAMMA"): [(S + 76*60 + 20, .60, 9, True, "x")]})
ok("no fills after minute 75", len(bets(con)) == 2)
clk.t += 600
d.quote()
ok("old offers forgotten", d.offers == {})
# API down
d, con, api, clk, said = desk()
go(d, clk)
api.set("GAMMA", .40, .56)
clk.t = T0
quiet(d.quote)
api.fail = 1
clk.t = T0 + 30
try:
    d.quote()
    r = False
except E:
    r = True
clk.t = T0 + 60
quiet(d.fill, P("GAMMA", 45, .60, 2))
ok("Kalshi down for one poll: old offer simply stays up", r and [x[1] for x in bets(con)] == [45])
# restart mid-call with a file database: call remembered, dollars remembered, no second message
f = tempfile.mktemp(suffix=".db")
con = sqlite3.connect(f)
d, con, api, clk, said = desk(con)
go(d, clk)
api.set("GAMMA", .40, .56)
clk.t = T0
quiet(d.quote)
clk.t = T0 + 30
quiet(d.fill, P("GAMMA", 20, .60, 5))
con.close()
con = sqlite3.connect(f)
d, con, _, clk, said2 = desk(con, api, t=T0 + 40)
quiet(d.quote)
T1 = clk.t
clk.t += 30
quiet(d.fill, {W("GAMMA"): [(T1 + 9, .70, 500, True, "x")]})
ok("restart mid-call: same call, still $5 in total, no second message", d.start == {EV: S} and abs(sum(x[3] for x in bets(con)) - 500) < .2 and said2 == [], bets(con))
# restart: histories arrive word by word, latest word first
d, con, api, clk, said = desk(t=S + 3000)
[quiet(d.seen, W(w), [(t - 4000, .5), (t, .98)]) for w, t in (("ZETA", S + 2900), ("ETA", S + 2000), ("ALPHA", S - 300), ("BETA", S))]
ok("restart: start found although words load out of order", d.start == {EV: S}, d.start)
con.close()
os.remove(f)
# false alarm two days earlier
d, con, api, clk, said = desk(t=S - 172800)
go(d, clk, S - 172800)
clk.t = S
[quiet(d.seen, W(w), [(t - 4000, .5), (t, .98)]) for w, t in (("ZETA", S - 200), ("ETA", S))]
ok("false alarm two days before: the real call is still caught", d.start == {EV: S})
[quiet(d.seen, W(w), [(t - 4000, .5), (t, .98)]) for w, t in (("IOTA", S + 5000), ("KAPPA", S + 5100))]
ok("words said late in the same call do not restart it", d.start == {EV: S})
# other markets ignored; results message
ok("only earnings calls", (d.seen("KXFEDMENTION-27JAN-X", [(1, .5), (100, .98)]), "KXFEDMENTION-27JAN-X" not in d.said and "KXFEDMENTION-27JAN-X" not in d.last)[1])
d, con, api, clk, said = desk(dec=lambda: {1: "bet", 2: "bet", 3: "half the account is already in open bets"})
go(d, clk)
[api.set(w, .40, .56) for w in ("GAMMA", "DELTA", "OMEGA")]
clk.t = T0
quiet(d.quote)
clk.t = T0 + 30
[quiet(d.fill, P(w, 20, .60, 500)) for w in ("GAMMA", "DELTA", "OMEGA")]
clk.t = S + 80*60
d.report()
n1 = len(said)
con.execute("UPDATE call_bets SET result=CASE WHEN ticker LIKE '%DELTA' THEN 'LOSS' ELSE 'WIN' END")
d.report()
d.report()
ok("result message once, only after everything settled, only what was bet", n1 == 1 and len(said) == 2 and "+$1.11" in said[1][0], said[1][0])
print("      ", said[1][1].replace("\n", " / "))
d, con, api, clk, said = desk(terms=(5.0, "half the account is already in open bets"))
go(d, clk)
api.set("GAMMA", .40, .56)
clk.t = T0
quiet(d.quote)
clk.t = S + 80*60
d.report()
ok("says so when the account cannot bet, and when nobody took the offers", "only watching, half the account" in said[0][1] and "no bets" in said[1][0], said[1][:2])
for bid, ask, no, left in ((.40, .56, 45, 5.0), (.50, .75, 26, 2.5)):
    d, con, api, clk, said = desk()
    go(d, clk)
    api.set("GAMMA", bid, ask)
    clk.t = T0
    quiet(d.quote)
    clk.t = T0 + 30
    quiet(d.fill, P("GAMMA", 20, .95, 500))
    b = bets(con)
    ok("priced at %dc: at most $%.2f" % (100*ask - 1, left), [x[1] for x in b] == [no] and abs(b[0][3] - 100*left) < .2, b)
d, con, api, clk, said = desk()
go(d, clk)
api.set("GAMMA", .50, .75)
clk.t = T0
quiet(d.quote)
clk.t = T0 + 30
quiet(d.fill, P("GAMMA", 20, .95, 500))
api.set("GAMMA", .40, .56)
quiet(d.quote)
clk.t = T0 + 60
quiet(d.fill, P("GAMMA", 45, .70, 500))
b = bets(con)
ok("price falls back under 60c: the other half goes in there, $5 in all", [x[1] for x in b] == [26, 45] and abs(sum(x[3] for x in b) - 500) < .3, b)
f = tempfile.mktemp(suffix=".db")
con = sqlite3.connect(f)
d, con, api, clk, said = desk(con)
go(d, clk)
api.set("GAMMA", .50, .75)
clk.t = T0
quiet(d.quote)
clk.t = T0 + 30
quiet(d.fill, P("GAMMA", 20, .95, 500))
con.close()
con = sqlite3.connect(f)
d, con, _, clk, _ = desk(con, api, t=T0 + 40)
quiet(d.quote)
n1 = dict(d.offers)
api.set("GAMMA", .40, .56)
clk.t += 30
quiet(d.quote)
ok("restart: remembers that the high half is used, the rest still open", n1 == {} and d.offers[W("GAMMA")][0][2] == .55 and abs(d.left[W("GAMMA")] - 2.5) < .01, (n1, d.left))
con.close()
os.remove(f)
d, con, api, clk, said = desk()
go(d, clk)
api.set("GAMMA", .42, .56)
clk.t = T0
quiet(d.quote)
n0 = len(d.offers)
api.set("GAMMA", .40, .56)
clk.t += 30
quiet(d.quote)
n1 = len(d.offers)
api.set("GAMMA", .50, .56)
clk.t += 30
quiet(d.quote)
clk.t += 30
quiet(d.fill, P("GAMMA", 75, .80, 50))
ok("offer only while the gap is 15c or more, taken down when it closes", n0 == 0 and n1 == 1 and bets(con) == [], bets(con))
for b, a, x in ((.40, .56, .55), (.54, .55, None), (.0, .0, None), (.05, .20, None), (.55, .75, .74), (.0, .45, .44), (.30, .61, .60), (.15, .31, .30), (.10, .30, None), (.41, .56, .55), (.42, .56, None), (.70, .91, .90), (.70, .92, None), (.46, .61, .60)):
    assert calls.offer_price(b, a) == x, (b, a, calls.offer_price(b, a))
print("PASS offer prices")
