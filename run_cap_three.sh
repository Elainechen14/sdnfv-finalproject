#!/usr/bin/env bash
set -euo pipefail
[[ -f experiment/cap_control.py ]] || { echo "Apply the Cap runner patch first." >&2; exit 1; }
grep -q '^sch_codel_purge_cap ' /proc/modules || { echo "Load sch_codel_purge_cap first." >&2; exit 1; }
sudo -v
output_dir="${PURGE_OUTPUT_DIR:-$PWD/results/purge_cap}"
mkdir -p "$output_dir"
batch=$(mktemp -d "$output_dir/codel-cap-three.XXXXXX")
printf 'pair\trun_directory\n' > "$batch/cap-runs.tsv"
dirs=()
for pair in 1 2 3; do
    log="$batch/run-$pair.log"
    sudo dmesg > "$batch/run-$pair.before"
    make run AQM=codel_purge_cap BUFFER=830 SCALE=0.2 PURGE=0 \
        DATAPATH="${DATAPATH:-kernel}" 2>&1 | tee "$log"
    sudo dmesg > "$batch/run-$pair.after"
    { diff -u "$batch/run-$pair.before" "$batch/run-$pair.after" || [[ $? == 1 ]]; } |
        awk '/^\+.*codel_purge_cap (arm|commit|execute|release) dev=rtr-eth1 /' > "$batch/run-$pair.cap.log"
    dir=$(sed -n 's|^=== output: /work/||p' "$log" | tail -n 1)
    if [[ "$dir" != results/raw/fig7-quick/codel_purge_cap-830/* ||
          ! -s "$dir/summary.csv" || ! -s "$dir/events.csv" || ! -s "$dir/queue.csv" ||
          $(grep -c '^=== cap commit ACK:' "$log") != 3 ||
          $(wc -l < "$dir/queue.csv") -lt 501 ]]; then
        echo "Incomplete Cap run: $log" >&2
        exit 1
    fi
    dirs+=("$dir")
    printf '%s\t%s\n' "$pair" "$dir" >> "$batch/cap-runs.tsv"
done
tar -czf "$batch.tar.gz" "${dirs[@]}" -C "$(dirname "$batch")" "$(basename "$batch")"
tar -tzf "$batch.tar.gz" > /dev/null
printf 'Archive: %s.tar.gz\n' "$batch"
