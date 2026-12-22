#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

[[ $# -le 1 ]] || { echo "Usage: bash scripts/verify_purge.sh [purge|cap|all]" >&2; exit 2; }
mode=${1:-all}
case "$mode" in purge|cap|all) ;; *) echo "Unknown mode: $mode" >&2; exit 2 ;; esac
sudo -v
output_dir="${PURGE_OUTPUT_DIR:-$PWD/results/purge_cap}"
mkdir -p "$output_dir"
logs=$(mktemp -d "$output_dir/purge-verification.XXXXXX")
if [[ "$mode" == purge || "$mode" == all ]]; then
    bash test_purge_boundary.sh | tee "$logs/purge.log"
    python3 scripts/check_purge_test.py purge "$logs/purge.log"
fi
if [[ "$mode" == cap || "$mode" == all ]]; then
    bash kernel/codel_purge_cap/test_cap.sh | tee "$logs/cap.log"
    python3 scripts/check_purge_test.py cap "$logs/cap.log"
fi
printf 'Verification logs: %s\n' "$logs"
