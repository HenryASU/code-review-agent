#!/usr/bin/env bash
# Unzip the c-CRAB release into the layout validation/run_trackb.py expects:
#   $DATA/testgen_combined/testgen_combined/<instance>/result.json
#   $DATA/reviews_combined/reviews_combined/claude-code/<instance>/result.json
#   $DATA/results_eval_claude-code/results_eval_claude-code/<instance>/result.json
#
# Usage: validation/prepare_data.sh CCRAB_CHECKOUT DATA_DIR
#   CCRAB_CHECKOUT  a clone of https://github.com/c-CRAB-Benchmark/dataset (needs raw_results_compressed/)
#   DATA_DIR        where to unpack (outside this repo; about 50 MB)
set -euo pipefail

ccrab=${1:?usage: prepare_data.sh CCRAB_CHECKOUT DATA_DIR}
data=${2:?usage: prepare_data.sh CCRAB_CHECKOUT DATA_DIR}
zips="$ccrab/raw_results_compressed"

for name in testgen_combined reviews_combined results_eval_claude-code; do
  [ -f "$zips/$name.zip" ] || { echo "missing $zips/$name.zip" >&2; exit 1; }
  mkdir -p "$data/$name"
  # The zips hold a single top-level folder of the same name, which gives the doubled path above.
  unzip -q -o "$zips/$name.zip" -d "$data/$name"
done

for name in testgen_combined reviews_combined results_eval_claude-code; do
  [ -d "$data/$name/$name" ] || { echo "unexpected layout under $data/$name" >&2; exit 1; }
done
echo "ok: $(ls "$data/testgen_combined/testgen_combined" | wc -l | tr -d ' ') instances with tests in $data"
