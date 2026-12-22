import argparse
import bisect
import json
import tarfile
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean

parser = argparse.ArgumentParser()
parser.add_argument("comparison_archive", type=Path)
parser.add_argument("cap_archive", type=Path)
parser.add_argument("--out", type=Path, default=Path("cap-comparison"))
args = parser.parse_args()
folder = args.out
folder.mkdir(parents=True, exist_ok=True)
series = defaultdict(list)
durations = []
transport = []
for archive, manifest_name in [(args.comparison_archive, "comparison.tsv"),
                               (args.cap_archive, "cap-runs.tsv")]:
    with tarfile.open(archive) as bundle:
        def read(name):
            with bundle.extractfile(name) as fp:
                return fp.read().decode("utf-8")

        def rows(name, delimiter=","):
            return list(csv.DictReader(read(name).splitlines(), delimiter=delimiter))

        manifests = [n for n in bundle.getnames() if n.endswith("/" + manifest_name)]
        if len(manifests) != 1:
            raise ValueError(f"Expected one {manifest_name} in {archive}")
        for run in rows(manifests[0], "\t"):
            pair = int(run["pair"])
            mode = run.get("mode", "cap")
            directory = run["run_directory"]
            events = rows(directory + "/events.csv")
            queue = rows(directory + "/queue.csv")
            tcp = json.loads(read(directory + "/tcp_counters.json"))
            goodput = sum(
                json.loads(read(f"{directory}/iperf_h{i}.json"))["end"]["sum_received"]["bits_per_second"]
                for i in range(1, 5)) / 1e6
            counts = [sum(after.get(k, 0) - tcp["before"][h].get(k, 0)
                          for h, after in tcp["after"].items())
                      for k in ("TcpRetransSegs", "TcpExtTCPTimeouts")]
            transport.append((pair, mode, goodput, *counts))
            for event, following in zip(events, events[1:]):
                if not event["old_mbit"]:
                    continue
                old, new = int(event["old_mbit"]), int(event["new_mbit"])
                if old <= new:
                    continue
                start, end = float(event["time"]), float(following["time"])
                data = sorted(
                    (float(row["time"]) - start, float(row["delay_ms"]))
                    for row in queue if row["delay_ms"]
                    and start <= float(row["time"]) < end
                    and float(row["rate_mbit"]) == new)
                if not data:
                    raise ValueError(f"Missing samples: {directory}, {old} to {new}")
                series[old, new, pair, mode] = data
                above = sum(stop - time for (time, delay), stop in
                            zip(data, [t for t, _ in data[1:]] + [end - start])
                            if delay > 100)
                durations.append((pair, mode, old, new, above))

for filename, header, records in [
    ("delay-over-100ms.csv", ["pair", "mode", "old_mbps", "new_mbps", "seconds_above_100ms"], durations),
    ("transport.csv", ["pair", "mode", "goodput_mbps", "tcp_retransmits", "tcp_timeouts"], transport),
]:
    with (folder / filename).open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(header)
        writer.writerows(records)

for values in series.values():
    values.sort()

styles = [("baseline", "Original CoDel", "#175ba0", "none"),
          ("off", "Purge off", "#ba5523", "8 4"),
          ("on", "Purge on", "#127450", "2 3"),
          ("cap", "Purge + Cap", "#7a378b", "10 3 2 3")]

def interpolate(values, t):
    i = bisect.bisect_left(values, (t,))
    if i < len(values) and values[i][0] == t:
        return values[i][1]
    a, b = values[i - 1], values[i]
    return a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])

for old, new in [(100, 10), (10, 1), (50, 1)]:
    panels = [{mode: series[old, new, pair, mode] for mode, *_ in styles}
              for pair in (1, 2, 3)]
    all_series = [values for panel in panels for values in panel.values()]
    grid = [i / 10 for i in range(101)
            if max(v[0][0] for v in all_series) <= i / 10 <= min(v[-1][0] for v in all_series)]
    averages = {mode: [(t, mean(interpolate(panel[mode], t) for panel in panels))
                       for t in grid] for mode, *_ in styles}
    peak = max(y for v in all_series for _, y in v)
    step = 1000 if peak > 2000 else (500 if peak > 1000 else 250)
    ceiling = (int(peak / step) + 1) * step
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1010" height="690" viewBox="0 0 1010 690">',
           '<rect width="1010" height="690" fill="white"/>',
           '<g font-family="Arial,sans-serif" fill="#172538">']

    def label(x, y, content, size=14, anchor="start"):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}">{content}</text>')

    def line(x, y, x2, y2, color, dash="none", width=1):
        svg.append(f'<line x1="{x}" y1="{y}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-dasharray="{dash}" stroke-width="{width}"/>')

    label(48, 38, f"Queue delay after {old} → {new} Mbps", 26)
    for i, (_, title, color, dash) in enumerate(styles):
        x = 49 + i * 165
        line(x, 65, x + 28, 65, color, dash, 2)
        label(x + 35, 70, title)
    label(48, 96, "Estimated queue delay (ms)", 13)
    for i, panel in enumerate([*panels, averages]):
        x0 = 76 + 490 * (i % 2)
        top = 135 + 252 * (i // 2)
        bottom = top + 186
        label(x0, top - 10, f"Run {i + 1}" if i < 3 else "Mean of Runs 1–3", 17)
        for tick in range(0, ceiling + 1, step):
            y = bottom - 186 * tick / ceiling
            line(x0, y, x0 + 400, y, "#dce2e8")
            label(x0 - 8, y + 4, tick, 11, "end")
        for t in range(0, 11, 2):
            label(x0 + 40 * t, bottom + 18, t, 11, "middle")
        for mode, _, color, dash in styles:
            points = " ".join(f"{x0+40*t:.2f},{bottom-186*y/ceiling:.2f}" for t, y in panel[mode])
            svg.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" stroke-dasharray="{dash}"/>')
    label(505, 630, "Seconds since rate drop", 14, "middle")
    label(505, 654, "Mean uses a shared 0.1 s grid. Cap runs were collected in a later batch.", 12, "middle")
    stem = folder / f"codel-cap-comparison-{old}-to-{new}"
    stem.with_suffix(".svg").write_text("\n".join(svg + ["</g></svg>"]), encoding="utf-8")
    with stem.with_suffix(".csv").open("w", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["seconds_after_rate_drop", "baseline_mean_ms", "off_mean_ms", "on_mean_ms", "cap_mean_ms"])
        for i, t in enumerate(grid):
            writer.writerow([t, *(round(averages[m][i][1], 3) for m, *_ in styles)])
