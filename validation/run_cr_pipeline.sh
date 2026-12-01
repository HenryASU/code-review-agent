#!/usr/bin/env bash
# Fix CodeRabbit's reviews with crfix and the stock resolver as they arrive; survives crashes and usage caps.
# Usage: validation/run_cr_pipeline.sh [cr_pipeline.py args...]    Log: ~/ccrab-work/cr_pipeline.log
# Stop: pkill -f run_cr_pipeline; pkill -f cr_pipeline.py.  Rerun to resume (finished cells are skipped).
# Inside: usage caps are waited out by crfix itself (see crfix/claude_code.py); a cell that still fails is
# retried with growing waits (cr_pipeline.py); a crash of the watcher itself is restarted here after 60 s.
# A reboot or logout stops everything: rerun this script.
set -uo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
log=$HOME/ccrab-work/cr_pipeline.log
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 1; }
if [ "${1:-}" = "--inner" ]; then
  shift
  until PYTHONPATH="$repo" "$repo/.venv/bin/python" -u "$repo/validation/cr_pipeline.py" \
      --ccrab "$HOME/ccrab-work/ccrab" --data "$HOME/ccrab-work/data" "$@"; do
    echo "$(date '+%F %T') watcher crashed; restarting in 60s"; sleep 60
  done
  exit 0
fi
nohup caffeinate -imsu "$0" --inner "$@" >> "$log" 2>&1 &
echo "started (pid $!), log: $log"
