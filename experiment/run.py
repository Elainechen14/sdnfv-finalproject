#!/usr/bin/env python3
"""Run one Fig. 7-style experiment (make run, make fig7).

    python3 experiment/run.py --config experiment/configs/fig7.yaml --aqm codel --buffer 830

Output folder results/raw/<name>/<aqm>-<buffer>/<time>/:
    config.json        settings actually used      meta.json          git commit, kernel, timing
    events.csv         real times of rate changes  queue.csv          queue sampled every 100 ms
    ping.txt           ping probe h5 -> r1         port_stats.csv     controller port statistics
    controller.log     controller log              iperf_h*.json      per-flow iperf3 results
    tcp_counters.json  retransmits and timeouts    qdisc_final.json   final qdisc counters
    summary.csv        per-segment numbers (also printed at the end)
    clock.csv          monotonic vs wall clock (all times in the run are monotonic)
"""
import argparse
import csv
import json
import math
import platform
import signal
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml
from mininet.log import setLogLevel

import common
import monitor
import topo
import traffic
from bottleneck import Bottleneck


def load_config(args):
    cfg = yaml.safe_load(Path(args.config).read_text())
    if args.aqm:
        cfg["aqm"] = args.aqm
    if args.buffer:
        cfg["buffer_pkts"] = args.buffer
    cfg["scale"] = args.scale
    if cfg["aqm"] == "codel_purge":
        cfg["purge"] = args.purge
    if args.scale != 1:          # shorter segments for a quick trial run
        cfg["schedule"] = [[rate, seconds * args.scale] for rate, seconds in cfg["schedule"]]
        cfg["name"] += "-quick"
    return cfg


def git_info():
    def git(*args):
        out = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(common.REPO), *args],
                             capture_output=True, text=True)
        return out.stdout.strip()
    return {"commit": git("rev-parse", "HEAD") or "unknown",
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}


def tcp_counters(hosts):
    counters = {}
    for host in hosts:
        out = host.cmd("nstat -asz TcpRetransSegs TcpExtTCPTimeouts")
        counters[host.name] = {line.split()[0]: int(line.split()[1])
                               for line in out.splitlines()
                               if line and line.split()[0].startswith("Tcp")}
    return counters


def log_rate_change(events_writer, old_mbit, new_mbit, tc_rate):
    events_writer.writerow([f"{time.monotonic():.3f}", f"{time.time():.3f}",
                            old_mbit if old_mbit is not None else "", new_mbit, tc_rate])


def run_schedule(bn, schedule, events_writer, purge=False):
    """Apply [rate, seconds] steps on absolute deadlines; return the segments."""
    t0 = time.monotonic()
    offset, previous, segments = 0.0, None, []
    for rate, seconds in schedule:
        time.sleep(max(0, t0 + offset - time.monotonic()))
        if previous is not None:
            cap_mode = bn.aqm == "codel_purge_cap"
            if cap_mode:
                if rate < previous:
                    bn.cap_control("arm", previous, rate)
                else:
                    bn.cap_control("cancel")
            try:
                bn.set_rate(rate)
            except Exception:
                if cap_mode:
                    bn.cap_control("cancel")
                raise
            if cap_mode and rate < previous:
                bn.cap_control("commit", previous, rate)
                print(f"=== cap commit ACK: {previous} -> {rate} Mbps", flush=True)
        # tc_rate: what tc reports after the change, to prove it was applied
        log_rate_change(events_writer, previous, rate, bn.applied_rate())
        if purge and previous is not None:
            bn.notify_purge(previous, rate)
            print(f"=== purge notification ACK: {previous} -> {rate} Mbps "
                  f"at monotonic {time.monotonic():.6f}", flush=True)
        segments.append((rate, t0 + offset, t0 + offset + seconds))
        offset += seconds
        previous = rate
    time.sleep(max(0, t0 + offset - time.monotonic()))
    return segments


def summarize(run_dir, state, segments, t0):
    """Per segment: delay from queue.csv; throughput measured at the router
    (qdisc sent bytes) and, as a cross-check, by the controller (port stats)."""
    queue_csv, ports_csv = run_dir / "queue.csv", run_dir / "port_stats.csv"
    rows = []
    for rate, start, end in segments:
        queue = monitor.queue_rows(queue_csv, start, end)
        delays = [float(r["delay_ms"]) for r in queue if r["delay_ms"]]
        mbps = monitor.router_throughput_mbps(queue_csv, start, end)
        ctrl = monitor.bottleneck_throughput_mbps(ports_csv, state, start, end)
        sent = int(queue[-1]["sent_bytes"]) - int(queue[0]["sent_bytes"]) if len(queue) > 1 else 0
        rows.append({
            "start_s": round(start - t0), "end_s": round(end - t0), "rate_mbit": rate,
            "median_delay_ms": round(statistics.median(delays), 1) if delays else "",
            "p95_delay_ms": round(statistics.quantiles(delays, n=20)[18], 1) if len(delays) > 1 else "",
            "throughput_mbps": round(mbps, 2) if mbps is not None else "",
            "controller_mbps": round(ctrl, 2) if ctrl is not None else "",
            "utilization": round(mbps / rate, 3) if mbps is not None else "",
            "transferred_mb": round(sent / 1e6, 1),
        })
    with open(run_dir / "summary.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def print_summary(cfg, rows, tcp, clock_steps, t0):
    print(f"\n----- RUN SUMMARY: {cfg['name']}, aqm={cfg['aqm']}, buffer={cfg['buffer_pkts']} -----")
    print(f"  {'time (s)':>10} {'rate':>6} {'median delay':>13} {'p95 delay':>10} "
          f"{'throughput':>11} {'(controller)':>12} {'util':>6}")
    for r in rows:
        print(f"  {r['start_s']:>4}-{r['end_s']:<5} {r['rate_mbit']:>6} "
              f"{r['median_delay_ms']:>10} ms {r['p95_delay_ms']:>7} ms "
              f"{r['throughput_mbps']:>6} Mbps {r['controller_mbps']:>9} Mbps {r['utilization']:>6}")
    total = sum(r["transferred_mb"] for r in rows)
    retrans = sum(a.get("TcpRetransSegs", 0) - tcp["before"][h].get("TcpRetransSegs", 0)
                  for h, a in tcp["after"].items())
    timeouts = sum(a.get("TcpExtTCPTimeouts", 0) - tcp["before"][h].get("TcpExtTCPTimeouts", 0)
                   for h, a in tcp["after"].items())
    print(f"  total transferred: {total:.0f} MB, TCP retransmits: {retrans}, timeouts: {timeouts}")
    if clock_steps:
        steps = ", ".join(f"{step:+.1f} s at {mono - t0:.0f} s" for mono, step in clock_steps)
        print(f"  note: the wall clock was stepped ({steps}); the results use the")
        print("        monotonic clock and are not affected (see clock.csv)")
    print("-" * 82)


def main():
    parser = argparse.ArgumentParser(description="Run one Fig. 7-style experiment")
    parser.add_argument("--config", default=str(common.REPO / "experiment/configs/fig7.yaml"))
    parser.add_argument("--aqm", choices=["pfifo", "red", "codel", "codel_purge", "codel_purge_cap"])
    parser.add_argument("--purge", action="store_true", help="enable rate notifications for codel_purge")
    parser.add_argument("--buffer", type=int, help="buffer size in packets")
    parser.add_argument("--scale", type=float, default=1.0,
                        help="multiply every segment length, e.g. 0.2 for a quick trial")
    args = parser.parse_args()
    cfg = load_config(args)
    if args.purge and cfg["aqm"] != "codel_purge":
        parser.error("--purge requires --aqm codel_purge")

    setLogLevel("warning")
    # e.g. results/raw/fig7/codel-830/<time>/
    case = f"{cfg['aqm']}-{cfg['buffer_pkts']}"
    if cfg["aqm"] == "codel_purge":
        case += "-on" if args.purge else "-off"
    run_dir = common.new_run_dir(cfg["name"], case)
    (run_dir / "config.json").write_text(json.dumps(cfg, indent=2) + "\n")
    total = sum(seconds for _, seconds in cfg["schedule"])
    print(f"=== {cfg['name']}: aqm={cfg['aqm']} buffer={cfg['buffer_pkts']} "
          f"datapath={common.DATAPATH}, {total:.0f} s")
    print(f"=== output: {run_dir}")

    meta = {"started": datetime.now().isoformat(timespec="seconds"),
            "git": git_info(), "kernel": platform.release(),
            "datapath": common.DATAPATH, "image": common.IMAGE}
    controller = net = mon = ping = None
    clock = monitor.ClockWatch(run_dir / "clock.csv")
    clock.start()
    try:
        controller = common.start_controller(run_dir, cfg["poll_interval_s"])
        net = topo.build_network()
        topo.configure(net)
        state = topo.write_state(net)
        (run_dir / "topology.json").write_text(json.dumps(state, indent=2) + "\n")
        # Warm-up: learns MACs and installs the flows. The first round can lose
        # a packet while flows are being installed, so allow a few rounds.
        for _ in range(3):
            loss = net.pingAll(timeout="1")
            if loss == 0:
                break
        else:
            raise RuntimeError(f"pingall still loses {loss:.0f}% before the experiment")

        senders = [net.get(name) for name in topo.SENDERS[:cfg["flows"]]]
        probe, receiver = net.get(topo.PROBE, topo.RECEIVER)
        traffic.start_servers(receiver, len(senders))

        bn = Bottleneck(state["router"]["pid"], topo.BOTTLENECK_IF)
        bn.setup(cfg["aqm"], cfg["schedule"][0][0], cfg["buffer_pkts"],
                 cfg["codel"]["target_ms"], cfg["codel"]["interval_ms"])
        before = tcp_counters(senders)

        mon = monitor.QueueMonitor(bn, run_dir / "queue.csv", cfg["queue_interval_s"])
        mon.start()
        ping = probe.popen(["ping", "-D", "-n", "-i", str(cfg["probe_interval_s"]), receiver.IP()],
                           stdout=open(run_dir / "ping.txt", "w"), stderr=subprocess.STDOUT)

        with open(run_dir / "events.csv", "w", newline="") as events_file:
            events = csv.writer(events_file)
            events.writerow(["time", "wall", "old_mbit", "new_mbit", "tc_rate"])
            t0 = time.monotonic()
            meta["t0_monotonic"], meta["t0_wall"] = t0, time.time()
            clients = traffic.start_clients(senders, receiver.IP(), math.ceil(total) + 1, run_dir)
            print("=== running ...", flush=True)
            segments = run_schedule(bn, cfg["schedule"], events, purge=args.purge)
        traffic.wait_clients(clients, timeout=30)

        ping.send_signal(signal.SIGINT)
        mon.stop()
        tcp = {"before": before, "after": tcp_counters(senders)}
        (run_dir / "tcp_counters.json").write_text(json.dumps(tcp, indent=2) + "\n")
        (run_dir / "qdisc_final.json").write_text(json.dumps(bn.stats(), indent=2) + "\n")
        time.sleep(1)                                     # last port-stats reply
        rows = summarize(run_dir, state, segments, t0)
        clock.stop()
        meta["wall_clock_steps"] = [[round(m - t0, 1), round(s, 3)] for m, s in clock.steps]
        print_summary(cfg, rows, tcp, clock.steps, t0)
        status = 0
    except KeyboardInterrupt:
        print("\n=== interrupted")
        status = 130
    except Exception as exc:
        print(f"\n=== RUN FAILED: {exc}")
        status = 1
    finally:
        if ping and ping.poll() is None:
            ping.kill()
        if mon and mon.is_alive():
            mon.stop()
        if net:
            traffic.stop_servers(net.get(topo.RECEIVER))
            net.stop()
        common.stop_controller(controller)
        if clock.is_alive():
            clock.stop()
        meta["finished"] = datetime.now().isoformat(timespec="seconds")
        meta["status"] = status
        (run_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
        common.fix_ownership(run_dir)
    return status


if __name__ == "__main__":
    sys.exit(main())
