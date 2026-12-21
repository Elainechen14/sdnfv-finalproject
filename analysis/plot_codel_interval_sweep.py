#!/usr/bin/env python3
"""Plot throughput, delay, and loss indicators across completed CoDel interval runs."""
import argparse
import bisect
import csv
import json
import math
import re
import statistics
import sys
from pathlib import Path

import matplotlib
import matplotlib.colors as mcolors

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import yaml  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "experiment"))
import common  # noqa: E402

COLOR = "#1baf7a"
INK, GRID = "#0b0b0b", "#e7e6e2"
PING_REPLY = re.compile(
    r"^\[(?P<wall>\d+(?:\.\d+)?)\].*?\btime[=<](?P<rtt>\d+(?:\.\d+)?)\s*ms\b")
PING_LOSS = re.compile(
    r"(?P<sent>\d+) packets transmitted,\s*(?P<received>\d+) received,\s*"
    r"(?P<loss>[\d.]+)% packet loss")


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def percentile(values, percentile_value):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile_value * len(ordered)) - 1)]


def wall_to_monotonic(wall_time, clock_rows, walls):
    index = bisect.bisect_right(walls, wall_time)
    left = max(0, min(index - 1, len(clock_rows) - 2))
    right = left + 1
    wall0, wall1 = walls[left], walls[right]
    mono0 = float(clock_rows[left]["monotonic"])
    mono1 = float(clock_rows[right]["monotonic"])
    if wall1 <= wall0:
        raise ValueError("clock.csv wall timestamps are not strictly increasing")
    fraction = (wall_time - wall0) / (wall1 - wall0)
    return mono0 + fraction * (mono1 - mono0)


def ping_metrics(run_dir, schedule):
    """Align ping RTT samples to monotonic rate segments and report run loss."""
    ping_path, clock_path = run_dir / "ping.txt", run_dir / "clock.csv"
    if not ping_path.exists() or not clock_path.exists():
        return None, None, "missing ping.txt or clock.csv"

    ping_text = ping_path.read_text()
    loss_match = PING_LOSS.search(ping_text)
    loss_pct = float(loss_match.group("loss")) if loss_match else None
    meta = json.loads((run_dir / "meta.json").read_text())
    if meta.get("wall_clock_steps"):
        return None, loss_pct, "wall clock stepped during run"

    clock_rows = read_csv(clock_path)
    if len(clock_rows) < 2:
        return None, loss_pct, "clock.csv has fewer than two samples"
    walls = [float(row["wall"]) for row in clock_rows]
    if any(right <= left for left, right in zip(walls, walls[1:])):
        return None, loss_pct, "clock.csv wall timestamps are not strictly increasing"

    events = read_csv(run_dir / "events.csv")
    if len(events) != len(schedule):
        return None, loss_pct, "events.csv does not match the configured schedule"
    starts = [float(event["time"]) for event in events]
    rtts_by_segment = [[] for _ in schedule]
    for line in ping_text.splitlines():
        match = PING_REPLY.search(line)
        if not match:
            continue
        received_mono = wall_to_monotonic(float(match.group("wall")), clock_rows, walls)
        rtt_ms = float(match.group("rtt"))
        sent_mono = received_mono - rtt_ms / 1000
        segment_index = bisect.bisect_right(starts, sent_mono) - 1
        if segment_index < 0:
            continue
        segment_end = starts[segment_index] + float(schedule[segment_index][1])
        if sent_mono < segment_end:
            rtts_by_segment[segment_index].append(rtt_ms)

    stats = []
    for values in rtts_by_segment:
        stats.append({
            "ping_replies": len(values),
            "ping_rtt_p50_ms": statistics.median(values) if values else None,
            "ping_rtt_p95_ms": percentile(values, 0.95) if values else None,
            "ping_rtt_p99_ms": percentile(values, 0.99) if values else None,
        })
    return stats, loss_pct, None


def run_metrics(run_dir, config):
    """Return run-level and per-segment metrics from a completed experiment."""
    rows = read_csv(run_dir / "summary.csv")
    throughput_segments = []
    delays = []
    transferred_mb = 0.0
    segments = []
    for row in rows:
        duration = float(row["end_s"]) - float(row["start_s"])
        if row["throughput_mbps"]:
            throughput_segments.append((float(row["throughput_mbps"]), duration))
        if row["p95_delay_ms"]:
            delays.append(float(row["p95_delay_ms"]))
        if row["transferred_mb"]:
            transferred_mb += float(row["transferred_mb"])
        segments.append({
            "start_s": int(row["start_s"]),
            "end_s": int(row["end_s"]),
            "rate_mbit": float(row["rate_mbit"]),
            "median_delay_ms": float(row["median_delay_ms"])
            if row["median_delay_ms"] else None,
            "p95_delay_ms": float(row["p95_delay_ms"]) if row["p95_delay_ms"] else None,
            "throughput_mbps": float(row["throughput_mbps"])
            if row["throughput_mbps"] else None,
            "utilization": float(row["utilization"]) if row["utilization"] else None,
            "transferred_mb": float(row["transferred_mb"])
            if row["transferred_mb"] else None,
        })

    ping_by_segment, ping_loss_pct, ping_error = ping_metrics(run_dir, config["schedule"])
    if ping_by_segment:
        for segment, ping_stats in zip(segments, ping_by_segment):
            segment.update(ping_stats)
    else:
        for segment in segments:
            segment.update({
                "ping_replies": 0,
                "ping_rtt_p50_ms": None,
                "ping_rtt_p95_ms": None,
                "ping_rtt_p99_ms": None,
            })

    measured_duration = sum(duration for _, duration in throughput_segments)
    if not measured_duration or not delays:
        raise ValueError(f"{run_dir}: summary.csv has no throughput or p95 delay data")
    average_throughput = sum(value * duration for value, duration in throughput_segments)
    average_throughput /= measured_duration

    qdisc = json.loads((run_dir / "qdisc_final.json").read_text())
    tcp = json.loads((run_dir / "tcp_counters.json").read_text())
    retransmits = sum(
        values.get("TcpRetransSegs", 0) - tcp["before"][host].get("TcpRetransSegs", 0)
        for host, values in tcp["after"].items()
    )
    timeouts = sum(
        values.get("TcpExtTCPTimeouts", 0) - tcp["before"][host].get("TcpExtTCPTimeouts", 0)
        for host, values in tcp["after"].items()
    )
    return {
        "average_throughput_mbps": average_throughput,
        "worst_segment_p95_delay_ms": max(delays),
        "transferred_mb": transferred_mb,
        "qdisc_drops": int(qdisc["drops"]),
        "tcp_retransmits": retransmits,
        "tcp_timeouts": timeouts,
        "ping_loss_pct": ping_loss_pct,
        "rtt_unavailable_reason": ping_error,
        "segments": segments,
    }


def load_runs(name, buffer, scheduled_intervals):
    root = common.RESULTS_DIR / name / f"codel-{buffer}"
    runs = []
    for run_dir in sorted(root.glob("*")):
        config_path, summary_path = run_dir / "config.json", run_dir / "summary.csv"
        if not run_dir.is_dir() or not config_path.exists() or not summary_path.exists():
            continue
        config = json.loads(config_path.read_text())
        interval = config.get("codel", {}).get("interval_ms")
        if config.get("aqm") != "codel" or config.get("buffer_pkts") != buffer:
            continue
        if type(interval) is not int or interval not in scheduled_intervals:
            continue

        runs.append({
            "interval_ms": interval,
            "run": run_dir.relative_to(common.RESULTS_DIR).as_posix(),
            **run_metrics(run_dir, config),
        })
    return runs


def style_axes(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#52514e")
    ax.tick_params(colors="#52514e", labelsize=9)
    ax.yaxis.label.set_color(INK)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot(runs, intervals, name, out_png):
    fig, (ax_throughput, ax_delay) = plt.subplots(
        2, 1, figsize=(8, 7), sharex=True)
    for ax in (ax_throughput, ax_delay):
        style_axes(ax)

    metric_axes = (
        (ax_throughput, "average_throughput_mbps", "Average throughput (Mbps)"),
        (ax_delay, "worst_segment_p95_delay_ms", "Worst segment p95 queueing delay (ms)"),
    )
    for ax, metric, ylabel in metric_axes:
        for interval in intervals:
            values = [run[metric] for run in runs if run["interval_ms"] == interval]
            if not values:
                continue
            jitter = [(index - (len(values) - 1) / 2) * 0.8 for index in range(len(values))]
            ax.scatter([interval + offset for offset in jitter], values,
                       color=COLOR, alpha=0.45, s=24, zorder=2)
            mean = statistics.mean(values)
            deviation = statistics.stdev(values) if len(values) > 1 else 0
            ax.errorbar(interval, mean, yerr=deviation, fmt="o-", color=COLOR,
                        capsize=3, linewidth=1.5, markersize=5, zorder=3)
        ax.set_ylabel(ylabel)

    ax_throughput.set_title(
        f"CoDel interval sweep ({name}) - points: runs; line: mean +/- 1 SD",
        loc="left", fontsize=11, color=INK)
    ax_delay.set_xlabel("CoDel interval (ms)", color=INK)
    ax_delay.set_xticks(intervals)
    fig.subplots_adjust(left=0.12, right=0.96, top=0.92, bottom=0.1, hspace=0.28)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def interval_values(runs, interval, metric):
    return [run[metric] for run in runs
            if run["interval_ms"] == interval and run[metric] is not None]


def mean_and_deviation(values):
    return statistics.mean(values), statistics.stdev(values) if len(values) > 1 else 0


def plot_segment_metrics(runs, intervals, name, out_png):
    segment_keys = sorted({
        (segment["start_s"], segment["end_s"], segment["rate_mbit"])
        for run in runs for segment in run["segments"]
    })
    colors = plt.get_cmap("tab10").colors
    specs = (
        ("median_delay_ms", "Median queueing delay by segment (ms)", True),
        ("p95_delay_ms", "P95 queueing delay by segment (ms)", True),
        ("throughput_mbps", "Throughput by segment (Mbps)", False),
    )
    fig, axes = plt.subplots(3, 1, figsize=(10, 12), sharex=True)
    for ax, (metric, ylabel, symlog) in zip(axes, specs):
        style_axes(ax)
        for index, key in enumerate(segment_keys):
            xs, means, deviations = [], [], []
            for interval in intervals:
                values = [
                    segment[metric]
                    for run in runs if run["interval_ms"] == interval
                    for segment in run["segments"]
                    if (segment["start_s"], segment["end_s"], segment["rate_mbit"]) == key
                    and segment[metric] is not None
                ]
                if values:
                    mean, deviation = mean_and_deviation(values)
                    xs.append(interval)
                    means.append(mean)
                    deviations.append(deviation)
            if not xs:
                continue
            start, end, rate = key
            label = f"{start}-{end}s ({rate:g} Mbps)"
            ax.errorbar(xs, means, yerr=deviations, fmt="o-", color=colors[index % len(colors)],
                        capsize=2, linewidth=1.2, markersize=4, label=label)
        if symlog:
            ax.set_yscale("symlog", linthresh=1)
        ax.set_ylabel(ylabel)
        ax.legend(loc="best", fontsize=8, frameon=False, ncol=2)

    axes[0].set_title(
        f"CoDel interval sweep ({name}) - per-segment means +/- 1 SD",
        loc="left", fontsize=11, color=INK)
    axes[-1].set_xlabel("CoDel interval (ms)", color=INK)
    axes[-1].set_xticks(intervals)
    fig.subplots_adjust(left=0.11, right=0.97, top=0.93, bottom=0.07, hspace=0.3)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def plot_network_metrics(runs, intervals, name, out_png):
    specs = (
        ("qdisc_drops", "AQM qdisc packet drops"),
        ("tcp_retransmits", "TCP retransmitted segments"),
        ("tcp_timeouts", "TCP timeouts"),
        ("ping_loss_pct", "Ping packet loss (%)"),
    )
    fig, axes = plt.subplots(4, 1, figsize=(8, 12), sharex=True)
    for ax, (metric, ylabel) in zip(axes, specs):
        style_axes(ax)
        for interval in intervals:
            values = interval_values(runs, interval, metric)
            if not values:
                continue
            jitter = [(index - (len(values) - 1) / 2) * 0.8
                      for index in range(len(values))]
            ax.scatter([interval + offset for offset in jitter], values,
                       color=COLOR, alpha=0.4, s=22, zorder=2)
            mean, deviation = mean_and_deviation(values)
            ax.errorbar(interval, mean, yerr=deviation, fmt="o", color=COLOR,
                        capsize=3, markersize=5, zorder=3)
        ax.set_ylabel(ylabel)

    axes[0].set_title(
        f"CoDel interval sweep ({name}) - points: runs; marker: mean +/- 1 SD",
        loc="left", fontsize=11, color=INK)
    axes[-1].set_xlabel("CoDel interval (ms)", color=INK)
    axes[-1].set_xticks(intervals)
    fig.subplots_adjust(left=0.14, right=0.96, top=0.93, bottom=0.08, hspace=0.28)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def plot_rtt_metrics(runs, intervals, name, out_png):
    segment_keys = sorted({
        (segment["start_s"], segment["end_s"], segment["rate_mbit"])
        for run in runs for segment in run["segments"]
    })
    colors = plt.get_cmap("tab10").colors
    specs = (
        ("ping_rtt_p50_ms", "Ping RTT p50 (ms)"),
        ("ping_rtt_p95_ms", "Ping RTT p95 (ms)"),
        ("ping_rtt_p99_ms", "Ping RTT p99 (ms)"),
    )
    fig, axes = plt.subplots(3, 1, figsize=(10, 12), sharex=True)
    for ax, (metric, ylabel) in zip(axes, specs):
        style_axes(ax)
        for index, key in enumerate(segment_keys):
            xs, means, deviations = [], [], []
            for interval in intervals:
                values = [
                    segment[metric]
                    for run in runs if run["interval_ms"] == interval
                    for segment in run["segments"]
                    if (segment["start_s"], segment["end_s"], segment["rate_mbit"]) == key
                    and segment[metric] is not None
                ]
                if values:
                    mean, deviation = mean_and_deviation(values)
                    xs.append(interval)
                    means.append(mean)
                    deviations.append(deviation)
            if not xs:
                continue
            start, end, rate = key
            ax.errorbar(xs, means, yerr=deviations, fmt="o-", color=colors[index % len(colors)],
                        capsize=2, linewidth=1.2, markersize=4,
                        label=f"{start}-{end}s ({rate:g} Mbps)")
        ax.set_ylabel(ylabel)
        ax.legend(loc="best", fontsize=8, frameon=False, ncol=2)

    axes[0].set_title(
        f"End-to-end ping RTT by rate segment ({name}) - means +/- 1 SD",
        loc="left", fontsize=11, color=INK)
    axes[-1].set_xlabel("CoDel interval (ms)", color=INK)
    axes[-1].set_xticks(intervals)
    fig.subplots_adjust(left=0.11, right=0.97, top=0.93, bottom=0.07, hspace=0.3)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def plot_rtt_throughput_tradeoff(runs, intervals, name, out_png):
    segment_keys = sorted({
        (segment["start_s"], segment["end_s"], segment["rate_mbit"])
        for run in runs for segment in run["segments"]
    })
    fig = plt.figure(figsize=(14, 8))
    grid = fig.add_gridspec(
        2, 4, width_ratios=(1, 1, 1, 0.06), wspace=0.45, hspace=0.38)
    axes = [fig.add_subplot(grid[row, col]) for row in range(2) for col in range(3)]
    colorbar_ax = fig.add_subplot(grid[:, 3])
    cmap = plt.get_cmap("viridis")
    norm = mcolors.Normalize(vmin=min(intervals), vmax=max(intervals))

    for ax, key in zip(axes, segment_keys):
        style_axes(ax)
        start, end, rate = key
        for interval in intervals:
            values = [
                (segment["ping_rtt_p95_ms"], segment["throughput_mbps"])
                for run in runs if run["interval_ms"] == interval
                for segment in run["segments"]
                if (segment["start_s"], segment["end_s"], segment["rate_mbit"]) == key
                and segment["ping_rtt_p95_ms"] is not None
                and segment["throughput_mbps"] is not None
            ]
            if not values:
                continue
            rtts, throughputs = zip(*values)
            mean_rtt, rtt_sd = mean_and_deviation(rtts)
            mean_throughput, throughput_sd = mean_and_deviation(throughputs)
            ax.errorbar(mean_rtt, mean_throughput, xerr=rtt_sd, yerr=throughput_sd,
                        fmt="o", color=cmap(norm(interval)), capsize=2, markersize=4)
        ax.set_title(f"{start}-{end}s ({rate:g} Mbps)", fontsize=9, color=INK)
        ax.set_xlabel("Ping RTT p95 (ms)")
        ax.set_ylabel("Throughput (Mbps)")

    for ax in axes[len(segment_keys):]:
        ax.set_visible(False)
    scalar_map = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
    fig.colorbar(scalar_map, cax=colorbar_ax, label="CoDel interval (ms)")
    fig.suptitle(f"RTT-throughput tradeoff by rate segment ({name})", color=INK)
    fig.subplots_adjust(left=0.08, right=0.93, top=0.9, bottom=0.1)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def write_runs_csv(runs, out_csv):
    fields = [
        "interval_ms", "run", "average_throughput_mbps",
        "worst_segment_p95_delay_ms", "transferred_mb", "qdisc_drops",
        "tcp_retransmits", "tcp_timeouts", "ping_loss_pct",
    ]
    with open(out_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for run in sorted(runs, key=lambda row: (row["interval_ms"], row["run"])):
            writer.writerow({field: run[field] for field in fields})


def write_segments_csv(runs, out_csv):
    fields = [
        "interval_ms", "run", "start_s", "end_s", "rate_mbit",
        "median_delay_ms", "p95_delay_ms", "throughput_mbps",
        "utilization", "transferred_mb", "ping_replies",
        "ping_rtt_p50_ms", "ping_rtt_p95_ms", "ping_rtt_p99_ms",
    ]
    with open(out_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for run in sorted(runs, key=lambda row: (row["interval_ms"], row["run"])):
            for segment in run["segments"]:
                writer.writerow({
                    "interval_ms": run["interval_ms"],
                    "run": run["run"],
                    **segment,
                })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=REPO / "experiment/configs/fig7.yaml",
                        help="scenario config defining name, buffer, and sweep intervals")
    parser.add_argument("--name", help="override scenario name (e.g. fig7-quick)")
    parser.add_argument("--buffer", type=int, help="override config buffer size")
    parser.add_argument("--out", type=Path, help="output directory (default results/<name>)")
    args = parser.parse_args()

    config = yaml.safe_load(args.config.read_text())
    intervals = config.get("codel_interval_schedule_ms")
    if not isinstance(intervals, list) or not intervals:
        parser.error("config must define a non-empty codel_interval_schedule_ms list")
    if any(type(value) is not int or value <= 0 for value in intervals):
        parser.error("each codel_interval_schedule_ms value must be a positive integer")
    name = args.name or config.get("name")
    buffer = args.buffer if args.buffer is not None else config.get("buffer_pkts")
    if not isinstance(name, str) or not name:
        parser.error("config must define a non-empty name or --name must be provided")
    if type(buffer) is not int or buffer <= 0:
        parser.error("config must define a positive buffer_pkts value or --buffer")

    intervals = sorted(set(intervals))
    runs = load_runs(name, buffer, set(intervals))
    if not runs:
        sys.exit(f"no completed CoDel interval runs found in "
                 f"{common.RESULTS_DIR / name / f'codel-{buffer}'}/")

    out_dir = args.out or REPO / "results" / name
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / "codel_interval_sweep.png"
    out_csv = out_dir / "codel_interval_sweep.csv"
    segment_png = out_dir / "codel_interval_sweep_segments.png"
    network_png = out_dir / "codel_interval_sweep_network.png"
    rtt_png = out_dir / "codel_interval_sweep_rtt.png"
    tradeoff_png = out_dir / "codel_interval_sweep_tradeoff.png"
    segments_csv = out_dir / "codel_interval_sweep_segments.csv"
    plot(runs, intervals, name, out_png)
    plot_segment_metrics(runs, intervals, name, segment_png)
    plot_network_metrics(runs, intervals, name, network_png)
    plot_rtt_metrics(runs, intervals, name, rtt_png)
    plot_rtt_throughput_tradeoff(runs, intervals, name, tradeoff_png)
    write_runs_csv(runs, out_csv)
    write_segments_csv(runs, segments_csv)

    found = {run["interval_ms"] for run in runs}
    missing = [interval for interval in intervals if interval not in found]
    print(f"plotted {len(runs)} run(s) across {len(found)} interval(s)")
    if missing:
        print("missing intervals (not plotted):", ", ".join(map(str, missing)))
    rtt_skipped = [run for run in runs if run["rtt_unavailable_reason"]]
    if rtt_skipped:
        print("RTT metrics unavailable for:",
              ", ".join(f"{run['run']} ({run['rtt_unavailable_reason']})" for run in rtt_skipped))
    print(f"wrote {out_png}, {segment_png}, {network_png}, {rtt_png}, {tradeoff_png}")
    print(f"wrote {out_csv} and {segments_csv}")
    common.fix_ownership(out_dir)


if __name__ == "__main__":
    main()
