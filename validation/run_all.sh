#!/usr/bin/env bash
# Run crfix (Track B) over all 184 c-CRAB benchmark instances on a Claude subscription, one at a time.
#
# Usage: validation/run_all.sh CCRAB_CHECKOUT DATA_DIR WORK_DIR [TAG] [extra run_trackb.py args...]
#   CCRAB_CHECKOUT  clone of c-CRAB-Benchmark/dataset (for results_pipeline_funnel/stage4_agent_resolved.jsonl)
#   DATA_DIR        output of validation/prepare_data.sh
#   WORK_DIR        scratch space for repo copies and the review-history cache (outside this repo)
#   TAG             results go to validation/results/trackb/claude-sonnet-4-6-claude-code-<TAG>/ (default: full)
#
# Restartable: instances that already have a result.json are skipped, so stop it (Ctrl-C or kill) and run
# the same command again to continue. Each image is deleted after its instance (keeps disk use to one image).
# Usage caps on the subscription are waited out inside crfix (see crfix/claude_code.py).
set -euo pipefail

ccrab=${1:?usage: run_all.sh CCRAB_CHECKOUT DATA_DIR WORK_DIR [TAG] [extra args]}
data=${2:?}
work=${3:?}
tag=${4:-full}
shift $(( $# < 4 ? $# : 4 ))

repo=$(cd "$(dirname "$0")/.." && pwd)
py="$repo/.venv/bin/python"
stage4="$ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl"

command -v claude >/dev/null || { echo "claude (Claude Code) not on PATH" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 1; }
[ -f "$stage4" ] || { echo "missing $stage4" >&2; exit 1; }
[ -d "$data/testgen_combined/testgen_combined" ] || { echo "run validation/prepare_data.sh first" >&2; exit 1; }
if [ -z "${GITHUB_TOKEN:-}" ] && command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  export GITHUB_TOKEN=$(gh auth token)  # review history comes from the GitHub API
fi
[ -n "${GITHUB_TOKEN:-}" ] || echo "warning: no GITHUB_TOKEN; crfix will run without review history" >&2
unset ANTHROPIC_API_KEY  # the claude-code backend strips it anyway; make the intent explicit

mkdir -p "$work"
log="$work/run_all-$tag.log"
echo "logging to $log" >&2
# PYTHONPATH: on some Macs the venv's editable-install .pth file gets hidden and is skipped by Python 3.14.
PYTHONPATH="$repo" "$py" "$repo/validation/run_trackb.py" \
  --data "$data" --stage4 "$stage4" --work "$work" \
  --backend claude-code --model claude-sonnet-4-6 --max-turns 20 \
  --budget-usd 1000000 --tag "$tag" --jobs 1 "$@" all 2>&1 | tee -a "$log"
