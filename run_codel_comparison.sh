#!/usr/bin/env bash
set -euo pipefail

# Run from the Ubuntu repository root, with the Purge module already loaded.
[[ -f Makefile && -f experiment/purge_control.py ]] || {
    echo "Run from the project root after applying the runner and stats patches." >&2
    exit 1
}
grep -q '^sch_codel_purge ' /proc/modules || {
    echo "Load the tested sch_codel_purge module before running this script." >&2
    exit 1
}
sudo -v

output_dir="${PURGE_OUTPUT_DIR:-$PWD/results/purge_cap}"
mkdir -p "$output_dir"
batch=$(mktemp -d "$output_dir/codel-comparison.XXXXXX")
run_dirs=()
printf 'Logs: %s\n' "$batch"
printf 'pair\tmode\trun_directory\n' > "$batch/comparison.tsv"
: > "$batch/runs.tsv"

run_case() {
    local pair=$1 mode=$2 label aqm purge run_dir diff_status=0
    case "$mode" in
        baseline) aqm=codel; purge=0 ;;
        off) aqm=codel_purge; purge=0 ;;
        on) aqm=codel_purge; purge=1 ;;
    esac
    label="pair-$pair-$mode"
    printf '\n--- %s ---\n' "$label"
    sudo dmesg > "$batch/$label.before"
    make run AQM="$aqm" BUFFER=830 SCALE=0.2 PURGE="$purge" \
        DATAPATH="${DATAPATH:-kernel}" 2>&1 | tee "$batch/$label.log"
    sudo dmesg > "$batch/$label.after"
    diff -u "$batch/$label.before" "$batch/$label.after" > "$batch/$label.diff" || diff_status=$?
    if (( diff_status > 1 )); then
        echo "Cannot compare kernel logs for $label." >&2
        return 1
    fi
    awk '/^\+.*codel_purge (snapshot|execute) dev=rtr-eth1 /' \
        "$batch/$label.diff" > "$batch/$label.purge.log"

    run_dir=$(sed -n 's|^=== output: /work/||p' "$batch/$label.log" | tail -n 1)
    if [[ "$run_dir" != results/raw/fig7-quick/* ]]; then
        echo "Cannot locate result directory for $label." >&2
        return 1
    fi
    python3 - "$run_dir" "$mode" "$batch/$label.log" <<'PY'
import csv
import json
import sys
from pathlib import Path

directory, mode, log = sys.argv[1:]
root = Path(directory)
assert json.loads((root / "meta.json").read_text())["status"] == 0
config = json.loads((root / "config.json").read_text())
assert config["buffer_pkts"] == 830
assert config["codel"] == {"target_ms": 5, "interval_ms": 100}
assert config["aqm"] == ("codel" if mode == "baseline" else "codel_purge")
assert config.get("purge", False) == (mode == "on")
for name, minimum in [("events.csv", 6), ("summary.csv", 6), ("queue.csv", 500)]:
    with (root / name).open() as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) < minimum:
        raise SystemExit(f"{root / name}: expected at least {minimum} rows")
    if name == "events.csv":
        assert [float(row["new_mbit"]) for row in rows] == [100, 10, 1, 50, 1, 100]
for path in [root / "tcp_counters.json", *(root / f"iperf_h{i}.json" for i in range(1, 5))]:
    json.loads(path.read_text())
if mode == "on" and Path(log).read_text().count("purge notification ACK:") != 5:
    raise SystemExit("Expected five Purge notification acknowledgements")
PY
    run_dirs+=("$run_dir")
    printf '%s\t%s\t%s\n' "$pair" "$mode" "$run_dir" >> "$batch/comparison.tsv"
    # Preserve compatibility with plot_purge.py's off/on manifest.
    case "$mode" in
        off) printf 'run-%s-purge-0\t%s\n' "$((2 * pair - 1))" "$run_dir" >> "$batch/runs.tsv" ;;
        on)  printf 'run-%s-purge-1\t%s\n' "$((2 * pair))" "$run_dir" >> "$batch/runs.tsv" ;;
    esac
}

run_case 1 baseline
run_case 1 off
run_case 1 on
run_case 2 off
run_case 2 on
run_case 2 baseline
run_case 3 on
run_case 3 baseline
run_case 3 off

archive="$batch.tar.gz"
tar -czf "$archive" "${run_dirs[@]}" -C "$(dirname "$batch")" "$(basename "$batch")"
tar -tzf "$archive" > /dev/null
printf '\nArchive: %s\n' "$archive"
