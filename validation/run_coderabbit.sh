#!/usr/bin/env bash
# Keep collecting CodeRabbit reviews in the background until every instance is reviewed.
# Usage: validation/run_coderabbit.sh [collect_coderabbit.py args...]   (default: --set sample10)
# Log: ~/ccrab-work/cr_collect.log. Stop: pkill -f run_coderabbit; pkill -f collect_coderabbit. Rerun to resume.
# Rate limits and failed reviews are waited out inside collect_coderabbit.py; a crash of the collector itself
# is restarted here after 60 s. A reboot or logout stops everything: rerun this script.
set -uo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
log=$HOME/ccrab-work/cr_collect.log
if [ "${1:-}" = "--inner" ]; then
  shift
  args=("$@"); [ ${#args[@]} -gt 0 ] || args=(--set sample10)
  until PYTHONPATH="$repo" "$repo/.venv/bin/python" -u "$repo/validation/collect_coderabbit.py" \
      --ccrab "$HOME/ccrab-work/ccrab" "${args[@]}"; do
    echo "$(date '+%F %T') collector crashed; restarting in 60s"; sleep 60
  done
  exit 0
fi
nohup caffeinate -imsu "$0" --inner "$@" >> "$log" 2>&1 &
echo "started (pid $!), log: $log"
