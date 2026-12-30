# saved prices: open market = its quote, closed = the last quote kept fresh, decided = 0 or 1
import sys, sqlite3, types, os, tempfile
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
NOW = {}
class C:
    def get(self, path, params=None):
        return {"market": NOW[path.rsplit("/", 1)[1]]}
sys.modules["kalshi_client"] = types.SimpleNamespace(KalshiClient=C)
import resolve_alerts as R
R.time.sleep = lambda s: None
R.DB = os.path.join(tempfile.mkdtemp(), "marks.db")
if os.path.exists(R.DB):
    os.remove(R.DB)
c = R.db()
c.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, ticker TEXT, side TEXT, result TEXT, settled_ts TEXT)")
c.executemany("INSERT INTO alerts (ticker, side) VALUES (?, 'NO')", [("A",), ("B",), ("D",), ("E",)])
c.commit()
q = lambda st, b, a, r="": dict(status=st, yes_bid_dollars=b, yes_ask_dollars=a, result=r)
NOW.update({k: q("active", "0.1000", "0.2000") for k in "ABDE"})
R.resolve(False)
c.execute("UPDATE marks SET ts='2026-01-01'")
c.commit()
NOW.update(A=q("active", "0.3000", "0.4000"), B=q("closed", "0.0000", "1.0000"), D=q("determined", "0.0000", "1.0000", "no"), E=q("determined", "0.0000", "1.0000", "yes"))
R.resolve(False)
m = {t: (b, a, s > "2026-02") for t, b, a, s in c.execute("SELECT * FROM marks")}
ok = lambda n, x: print(("PASS " if x else "FAIL ") + n)
ok("open market: new quote", m["A"] == (.3, .4, True))
ok("closed market keeps its last quote and stays fresh", m["B"] == (.1, .2, True))
ok("decided NO: worth 0 for YES", m["D"] == (0., 0., True))
ok("decided YES: worth 1", m["E"] == (1., 1., True))
ok("nothing settled early", c.execute("SELECT count(*) FROM alerts WHERE result IS NOT NULL").fetchone()[0] == 0)
