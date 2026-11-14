#!/usr/bin/env python3
"""Draw our version of Fig. 7 from the latest runs (make plot).

Uses the newest results/raw/<name>/<aqm>-<buffer>/<time>/ folder for every
AQM (pfifo, red, codel) and buffer (830, 10) that exists.

    (A) queueing delay, 830-packet buffer, 0-10 s     like the paper's Fig. 7A
    (B) the same, zoomed to 0-1 s                      like Fig. 7B
    (C) cumulative data sent by the bottleneck,        like Fig. 7C
        solid = 830 packets, dashed = 10 packets

Writes results/<name>/fig7.png plus the numbers behind it:
    segments.csv   every run's per-segment summary (delay, throughput, ...)
    totals.csv     one row per run: total data, share of Tail Drop, source folder
                   (relative to results/raw/, e.g. fig7/codel-830/20261114-194355)

    python3 analysis/plot_fig7.py [--name fig7] [--out results/fig7]
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "experiment"))
import common  # noqa: E402

AQMS = ["pfifo", "red", "codel"]
BUFFERS = [830, 10]
LABEL = {"pfifo": "Tail Drop", "red": "RED", "codel": "CoDel"}
# Categorical slots 1-3 of the validated reference palette (all-pairs CVD safe).
COLOR = {"pfifo": "#2a78d6", "red": "#eb6834", "codel": "#1baf7a"}
INK, INK_2, GRID, GUIDE = "#0b0b0b", "#52514e", "#e7e6e2", "#b5b3ad"


RUN_TIME = re.compile(r"^\d{8}-\d{6}$")          # folder names written by new_run_dir


def latest_run(name, aqm, buffer):
    """Newest results/raw/<name>/<aqm>-<buffer>/<time>/ that finished (has summary.csv)."""
    runs = sorted(p for p in (common.RESULTS_DIR / name / f"{aqm}-{buffer}").glob("*")
                  if p.is_dir() and RUN_TIME.match(p.name) and (p / "summary.csv").exists())
    return runs[-1] if runs else None


def read_csv(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def load_run(run_dir):
    """Time series relative to the start of the run (t = 0 at the first rate)."""
    t0 = float(read_csv(run_dir / "events.csv")[0]["time"])
    rows = [r for r in read_csv(run_dir / "queue.csv") if float(r["time"]) >= t0]
    sent0 = int(rows[0]["sent_bytes"])
    return {
        "t": [float(r["time"]) - t0 for r in rows],
        "delay_s": [float(r["delay_ms"]) / 1000 if r["delay_ms"] else 0.0 for r in rows],
        "sent_mb": [(int(r["sent_bytes"]) - sent0) / 1e6 for r in rows],
        "summary": read_csv(run_dir / "summary.csv"),
        "config": json.loads((run_dir / "config.json").read_text()),
        "meta": json.loads((run_dir / "meta.json").read_text()),
    }


def style_axes(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK_2)
    ax.tick_params(colors=INK_2, labelsize=9)
    ax.yaxis.label.set_color(INK)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def mark_rate_changes(ax, schedule):
    edge = 0.0
    for _, seconds in schedule[:-1]:
        edge += seconds
        ax.axvline(edge, color=GUIDE, linewidth=0.8, linestyle=(0, (3, 3)), zorder=0)


def label_ends(ax, ends, x_end, min_gap):
    """Direct labels at the right end of each line, nudged apart vertically."""
    ends = sorted(ends, key=lambda e: e[0], reverse=True)
    placed = []
    for y, text, color, style in ends:
        if placed and placed[-1] - y < min_gap:
            y = placed[-1] - min_gap
        placed.append(y)
        ax.plot([x_end * 1.01, x_end * 1.035], [y, y], color=color, linestyle=style,
                linewidth=1.6, clip_on=False)
        ax.text(x_end * 1.045, y, text, color=INK, fontsize=9, va="center", clip_on=False)


def plot_rate_strip(ax, schedule):
    """Link rate over time, as a step line with each segment's rate above it."""
    times, rates, edge = [], [], 0.0
    for rate, seconds in schedule:
        times += [edge, edge + seconds]
        rates += [rate, rate]
        ax.text(edge + seconds / 2, rate * 1.7, f"{rate:g} Mb/s", ha="center", va="bottom",
                fontsize=9, color=INK_2)
        edge += seconds
    ax.plot(times, rates, color=INK_2, linewidth=1.6)
    ax.set_yscale("log")
    ax.set_ylim(0.5, 600)
    ax.set_yticks([1, 10, 100], labels=["1", "10", "100"])
    ax.minorticks_off()
    ax.set_ylabel("Mb/s")
    ax.set_title("Link rate", loc="left", fontsize=11, color=INK)


def plot(runs, schedule, out_png):
    total = sum(seconds for _, seconds in schedule)
    fig, axes = plt.subplots(4, 1, figsize=(10, 12), sharex=True,
                             gridspec_kw={"height_ratios": [0.45, 1, 1, 1.15]})
    ax_rate, ax_a, ax_b, ax_c = axes
    for ax in axes:
        style_axes(ax)
        mark_rate_changes(ax, schedule)
    plot_rate_strip(ax_rate, schedule)

    for ax, top in ((ax_a, 10.5), (ax_b, 1.0)):
        for aqm in AQMS:
            run = runs.get((aqm, 830))
            if run:
                ax.plot(run["t"], run["delay_s"], color=COLOR[aqm], linewidth=1.3,
                        label=LABEL[aqm])
        ax.set_ylim(0, top)
        ax.set_ylabel("queueing delay (s)")
    ax_a.set_title("(A) Queueing delay, 830-packet buffer", loc="left", fontsize=11, color=INK)
    ax_b.set_title("(B) Same runs, zoomed to 0-1 s", loc="left", fontsize=11, color=INK)

    ends = []
    for aqm in AQMS:
        for buffer, style in ((830, "-"), (10, "--")):
            run = runs.get((aqm, buffer))
            if run:
                ax_c.plot(run["t"], run["sent_mb"], color=COLOR[aqm], linestyle=style,
                          linewidth=1.6)
                ends.append((run["sent_mb"][-1], f"{LABEL[aqm]}, {buffer}",
                             COLOR[aqm], style))
    top = max(e[0] for e in ends) * 1.08
    ax_c.set_ylim(0, top)
    label_ends(ax_c, ends, total, min_gap=top * 0.06)
    ax_c.set_ylabel("data sent by the bottleneck (MB)")
    ax_c.set_title("(C) Cumulative data; solid: 830-packet buffer, dashed: 10 packets",
                   loc="left", fontsize=11, color=INK)
    ax_c.set_xlabel("time (s)", color=INK)
    ax_c.set_xlim(0, total)

    handles, labels = ax_a.get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False, fontsize=10,
               bbox_to_anchor=(0.45, 0.995))
    fig.subplots_adjust(left=0.08, right=0.82, top=0.93, bottom=0.05, hspace=0.38)
    fig.savefig(out_png, dpi=200, facecolor="#fcfcfb")
    plt.close(fig)


def write_tables(runs, out_dir):
    reference = runs.get(("pfifo", 830))
    ref_mb = (sum(float(r["transferred_mb"]) for r in reference["summary"])
              if reference else None)
    with open(out_dir / "segments.csv", "w", newline="") as f:
        fields = ["aqm", "buffer_pkts"] + list(next(iter(runs.values()))["summary"][0])
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for (aqm, buffer), run in runs.items():
            for row in run["summary"]:
                writer.writerow({"aqm": aqm, "buffer_pkts": buffer, **row})

    totals = []
    for (aqm, buffer), run in runs.items():
        mb = sum(float(r["transferred_mb"]) for r in run["summary"])
        totals.append({
            "aqm": aqm, "buffer_pkts": buffer, "transferred_mb": round(mb, 1),
            "percent_of_taildrop_830": round(100 * mb / ref_mb, 1) if ref_mb else "",
            "worst_p95_delay_ms": max(float(r["p95_delay_ms"] or 0) for r in run["summary"]),
            "run": run["dir"], "git_commit": run["meta"]["git"]["commit"][:10],
        })
    with open(out_dir / "totals.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(totals[0]))
        writer.writeheader()
        writer.writerows(totals)
    return totals


def main():
    parser = argparse.ArgumentParser(description="Draw Fig. 7 from the latest runs")
    parser.add_argument("--name", default="fig7", help="scenario name used by run.py")
    parser.add_argument("--out", type=Path, help="output folder (default results/<name>)")
    args = parser.parse_args()
    out_dir = args.out or REPO / "results" / args.name
    out_dir.mkdir(parents=True, exist_ok=True)

    runs = {}
    for aqm in AQMS:
        for buffer in BUFFERS:
            run_dir = latest_run(args.name, aqm, buffer)
            if run_dir:
                runs[(aqm, buffer)] = load_run(run_dir) | {
                    "dir": run_dir.relative_to(common.RESULTS_DIR).as_posix()}
    if not runs:
        sys.exit(f"no finished runs in {common.RESULTS_DIR / args.name}/<aqm>-<buffer>/")

    schedule = next(iter(runs.values()))["config"]["schedule"]
    plot(runs, schedule, out_dir / "fig7.png")
    totals = write_tables(runs, out_dir)

    print(f"{'run':<32} {'data (MB)':>10} {'vs Tail Drop 830':>17} {'worst p95 delay':>16}")
    for t in totals:
        share = f"{t['percent_of_taildrop_830']}%" if t["percent_of_taildrop_830"] != "" else "-"
        print(f"{t['run']:<32} {t['transferred_mb']:>10} {share:>17} "
              f"{t['worst_p95_delay_ms']:>13} ms")
    missing = [f"{a}-{b}" for a in AQMS for b in BUFFERS if (a, b) not in runs]
    if missing:
        print("missing runs (not plotted):", ", ".join(missing))
    print(f"wrote {out_dir / 'fig7.png'}, segments.csv, totals.csv")
    common.fix_ownership(out_dir)


if __name__ == "__main__":
    main()
