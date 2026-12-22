#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

timestamp=$(date '+%Y%m%d-%H%M%S')
mkdir -p results/purge_cap
result_dir="$PWD/results/purge_cap/purge_cap_$timestamp"
mkdir "$result_dir"
export PURGE_OUTPUT_DIR="$result_dir"
printf 'Results directory: %s\n' "$result_dir"
sudo -v
bash scripts/build_purge_modules.sh 2>&1 | tee "$result_dir/build.log"
bash scripts/verify_purge.sh all 2>&1 | tee "$result_dir/verification.log"
bash run_codel_comparison.sh 2>&1 | tee "$result_dir/comparison.log"
bash run_cap_three.sh 2>&1 | tee "$result_dir/cap.log"
comparison=$(sed -n 's/^Archive: //p' "$result_dir/comparison.log" | tail -n 1)
cap=$(sed -n 's/^Archive: //p' "$result_dir/cap.log" | tail -n 1)
[[ -s "$comparison" && -s "$cap" ]] || { echo "Missing experiment archives" >&2; exit 1; }
python3 analysis/plot_full_comparison.py "$comparison" "$cap" --out "$result_dir/figures"
printf '\nComparison data: %s\nCap data: %s\nFigures and CSV: %s/figures\n' "$comparison" "$cap" "$result_dir"
