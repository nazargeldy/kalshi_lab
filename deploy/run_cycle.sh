#!/bin/bash
cd /home/ubuntu/kalshi_lab
export PYTHONIOENCODING=utf-8
PY=/home/ubuntu/kalshi_alerts/.venv/bin/python
$PY src/resolve_alerts.py --quiet >> logs/resolve.log 2>&1
$PY src/paper_trader.py --html /home/ubuntu/kalshi_dash/docs/index.html >> logs/paper.log 2>&1
cd /home/ubuntu/kalshi_dash
git add -A docs/
if ! git diff --staged --quiet; then
  git -c user.name="kalshi-bot" -c user.email="bot@kalshi.local" commit -q -m "dashboard $(date -u +%Y-%m-%dT%H:%MZ)"
  git push -q origin main 2>>/home/ubuntu/kalshi_lab/logs/push.log
fi
