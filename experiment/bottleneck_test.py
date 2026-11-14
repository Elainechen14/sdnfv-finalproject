#!/usr/bin/env python3
"""Phase-4 sanity test for the bottleneck (make bottlenecktest).

  1. capacity : 4 CUBIC flows through a 100 Mbps bottleneck reach >= 95 Mbps,
                so this machine can run the full-rate Fig. 7 scenario.
  2. plateaus : with Tail Drop (pfifo, 830 packets) the queue stays full, so
                the delay equals buffer / rate: about 0.1, 0.2, 1 and 10 s at
                100, 50, 10 and 1 Mbps -- the Tail Drop plateaus of Fig. 7.
  3. aqm      : at 10 Mbps, CoDel and RED really drop early and keep the
                queue short (CoDel near its 5 ms target).

Outputs go to results/raw/tests/bottlenecktest/<time>/.
Use `--quick` for shorter phases (about 2 minutes instead of 4).
"""
import argparse
import shutil
import sys
import time

from mininet.log import setLogLevel

import common
import monitor
import topo
import traffic
from bottleneck import MTU, Bottleneck

BUFFER = 830
RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))


def run_flows(net, bn, run_dir, tag, duration, schedule=None):
    """Run 4 flows for `duration` s with a queue monitor. `schedule` is a list
    of (rate_mbit, seconds) applied back to back. Returns (start, segments)."""
    senders = [net.get(name) for name in topo.SENDERS]
    receiver = net.get(topo.RECEIVER)
    mon = monitor.QueueMonitor(bn, run_dir / f"queue_{tag}.csv")
    mon.start()
    start = time.monotonic()
    procs = traffic.start_clients(senders, receiver.IP(), duration + 2, run_dir, tag)
    segments = []
    for rate, seconds in schedule or [(bn.rate_mbit, duration)]:
        bn.set_rate(rate)
        seg_start = time.monotonic()
        time.sleep(seconds)
        segments.append((rate, seg_start, time.monotonic()))
    traffic.wait_clients(procs, timeout=30)
    mon.stop()
    return start, segments


def test_capacity(net, bn, run_dir, state, quick):
    duration = 12 if quick else 25
    bn.setup("pfifo", 100, BUFFER)
    cpu_before = monitor.cpu_times()
    start, _ = run_flows(net, bn, run_dir, "capacity", duration)
    cpu = monitor.cpu_busy_percent(cpu_before, monitor.cpu_times())
    time.sleep(1)
    rate = monitor.bottleneck_rate_mbps(run_dir / "port_stats.csv", state,
                                        start + duration * 0.4, start + duration - 1)
    if rate is None:
        record("capacity: 4 flows at 100 Mbps", False, "no port statistics")
        return
    record("capacity: 4 flows at 100 Mbps", rate >= 95,
           f"{rate:.1f} Mbps (need >= 95), CPU busy {cpu:.0f}%")


def test_plateaus(net, bn, run_dir, quick):
    step, last = (12, 30) if quick else (20, 40)
    schedule = [(100, step), (50, step), (10, step), (1, last)]
    bn.setup("pfifo", 100, BUFFER)
    _, segments = run_flows(net, bn, run_dir, "plateaus", sum(s for _, s in schedule), schedule)
    for rate, seg_start, seg_end in segments:
        expected = BUFFER * MTU * 8 / (rate * 1e6) * 1000          # ms
        measured = monitor.median_delay_ms(run_dir / "queue_plateaus.csv",
                                           (seg_start + seg_end) / 2, seg_end)
        if measured is None:
            record(f"tail-drop delay at {rate} Mbps", False, "no samples")
            continue
        ok = 0.8 * expected <= measured <= 1.15 * expected
        record(f"tail-drop delay at {rate} Mbps", ok,
               f"{measured / 1000:.2f} s (expected {expected / 1000:.2f} s)")


def test_aqm(net, bn, run_dir, state, quick):
    duration = 12 if quick else 20
    for aqm, max_delay_ms, counter in (("codel", 25, "drops"), ("red", 50, "red_early")):
        bn.setup(aqm, 10, BUFFER)
        start, _ = run_flows(net, bn, run_dir, aqm, duration)
        time.sleep(1)
        window = (start + duration * 0.4, start + duration - 1)
        delay = monitor.median_delay_ms(run_dir / f"queue_{aqm}.csv", *window)
        rows = monitor.queue_rows(run_dir / f"queue_{aqm}.csv", start, start + duration)
        acted = bool(rows) and int(rows[-1][counter] or 0) > 0
        rate = monitor.bottleneck_rate_mbps(run_dir / "port_stats.csv", state, *window)
        ok = delay is not None and delay <= max_delay_ms and acted
        detail = (f"median delay {delay:.1f} ms (need <= {max_delay_ms}), "
                  f"{counter}={rows[-1][counter] if rows else '?'}, "
                  f"link use {rate / 10 * 100:.0f}%" if delay is not None and rate else "no samples")
        record(f"{aqm} at 10 Mbps", ok, detail)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="shorter phases")
    args = parser.parse_args()

    setLogLevel("warning")
    run_dir = common.new_run_dir("tests", "bottlenecktest")
    print(f"=== phase-4 bottleneck test, datapath={common.DATAPATH}, "
          f"{'quick' if args.quick else 'full'} mode, output in {run_dir}")
    controller = net = None
    try:
        controller = common.start_controller(run_dir)
        net = topo.build_network()
        topo.configure(net)
        state = topo.write_state(net)
        shutil.copy(common.STATE_DIR / "topology.json", run_dir / "topology.json")
        net.pingAll(timeout="1")                          # installs the flows
        traffic.start_servers(net.get(topo.RECEIVER), len(topo.SENDERS))
        bn = Bottleneck(state["router"]["pid"], topo.BOTTLENECK_IF)

        print("--- 1/3 capacity");  test_capacity(net, bn, run_dir, state, args.quick)
        print("--- 2/3 tail-drop delay plateaus");  test_plateaus(net, bn, run_dir, args.quick)
        print("--- 3/3 CoDel and RED");  test_aqm(net, bn, run_dir, state, args.quick)
    except Exception as exc:
        record("test run", False, str(exc))
    finally:
        if net:
            traffic.stop_servers(net.get(topo.RECEIVER))
            net.stop()
        common.stop_controller(controller)
        common.fix_ownership(run_dir)

    print("\n----- BOTTLENECK TEST SUMMARY -----")
    for name, status, detail in RESULTS:
        print(f"  {name:<32} {status}  {detail}")
    failed = any(status == "FAIL" for _, status, _ in RESULTS)
    print("  => SOME CHECKS FAILED" if failed else "  => ALL PASS")
    print("-----------------------------------")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
