"""
Runs every check in this folder side by side: python tests/run.py

They need no network, no database and no packages: Kalshi, Telegram and the clock are
stand-ins. test_watch_replay.py feeds the Palo Alto watch the 3,802 real trades of
August to December 2026 (palo_alto_trades.json.gz, public data).
"""
import glob
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = int(os.environ.get("LIMIT", 120))     # seconds for all together; normally about 10
env = dict(os.environ, SHORT="1", PYTHONIOENCODING="utf-8")
jobs = [(f, subprocess.Popen([sys.executable, "-W", "ignore", f], cwd=HERE, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        for f in sorted(glob.glob(os.path.join(HERE, "test_*.py")))]
bad, end = 0, time.time() + LIMIT
for f, job in jobs:
    try:
        out = job.communicate(timeout=max(1, end - time.time()))[0]
    except subprocess.TimeoutExpired:
        job.kill()
        out = job.communicate()[0] + "\nFAIL not done after {} seconds".format(LIMIT).encode()
    lines = out.decode("utf-8", "replace").splitlines()
    failed = [x for x in lines if x.startswith("FAIL")]
    passed = sum(x.startswith("PASS") for x in lines)
    ok = job.returncode == 0 and not failed
    bad += not ok
    print("{:5s} {:22s} {}".format("ok" if ok else "FAIL", os.path.basename(f),
                                   "{} checks".format(passed) if passed else (lines or [""])[0][:110]))
    if not ok:
        print("\n".join("      " + x[:300] for x in (failed or lines[-8:])))
sys.exit(1 if bad else 0)
