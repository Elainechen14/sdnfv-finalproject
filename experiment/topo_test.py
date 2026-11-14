#!/usr/bin/env python3
"""Phase-3 acceptance test for the topology and the controller (make topotest).

  1. the controller starts and both switches connect to it
  2. every node reaches every other node, through the router (pingall)
  3. offloads are off on the bottleneck interface
  4. the base RTT from h5 to r1 is about 100 ms
  5. the bottleneck rate the controller derives from port statistics
     matches the throughput iperf3 measures

Outputs go to results/raw/tests/topotest/<time>/.
"""
import csv
import json
import re
import shutil
import statistics
import sys
import time

from mininet.log import setLogLevel

import common
import topo

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))


def check_controller_log(run_dir):
    log = (run_dir / "controller.log").read_text()
    ok = "switch 1 connected" in log and "switch 2 connected" in log
    record("switches connected to os-ken", ok)


def check_pingall(net):
    loss = net.pingAll(timeout="1")
    record("pingall through the router", loss == 0, f"{loss:.0f}% dropped")


def check_offloads(net):
    out = net.get(topo.ROUTER).cmd(f"ethtool -k {topo.BOTTLENECK_IF}")
    wanted = ["tcp-segmentation-offload: off",
              "generic-segmentation-offload: off",
              "generic-receive-offload: off",
              "tx-checksumming: off"]
    ok = all(w in out for w in wanted)
    record("offloads off on bottleneck", ok, "" if ok else "check: ethtool -k rtr-eth1")


def check_base_rtt(net):
    h5, r1 = net.get(topo.PROBE, topo.RECEIVER)
    out = h5.cmd(f"ping -c 20 -i 0.2 {r1.IP()}")
    match = re.search(r"= [\d.]+/([\d.]+)/", out)
    if not match:
        record("base RTT h5 -> r1", False, "ping failed")
        return
    avg = float(match.group(1))
    ok = topo.BASE_RTT_MS * 0.95 <= avg <= topo.BASE_RTT_MS * 1.15
    record("base RTT h5 -> r1", ok, f"avg {avg:.1f} ms, expected about {topo.BASE_RTT_MS}")


def check_port_stats(net, run_dir, state):
    h1, r1 = net.get("h1", topo.RECEIVER)
    r1.cmd("iperf3 -s -1 -D -p 5201")
    time.sleep(0.5)
    start = time.monotonic()
    out = h1.cmd(f"timeout 20 iperf3 -c {r1.IP()} -p 5201 -t 6 -J")
    end = time.monotonic()
    time.sleep(1.0)                                  # let the last stats reply arrive

    try:
        iperf_mbps = json.loads(out[out.index("{"):])["end"]["sum_received"]["bits_per_second"] / 1e6
    except (ValueError, KeyError):
        record("controller port stats vs iperf3", False, "iperf3 did not report a result")
        return

    dpid, port = state["bottleneck_monitor"]["dpid"], state["bottleneck_monitor"]["port"]
    with open(run_dir / "port_stats.csv") as f:
        rates = [float(row["rx_mbps"]) for row in csv.DictReader(f)
                 if int(row["dpid"]) == dpid and int(row["port"]) == port
                 and row["rx_mbps"] and start + 1.5 <= float(row["time"]) <= end - 1.0]
    if not rates:
        record("controller port stats vs iperf3", False, "no samples for the bottleneck port")
        return

    ctrl_mbps = statistics.mean(rates)
    ratio = ctrl_mbps / iperf_mbps
    # Port counters include Ethernet/IP/TCP headers (about +4%), iperf3 counts payload.
    ok = 0.9 <= ratio <= 1.25
    record("controller port stats vs iperf3", ok,
           f"controller {ctrl_mbps:.0f} Mbps, iperf3 {iperf_mbps:.0f} Mbps ({len(rates)} samples)")


def main():
    setLogLevel("warning")
    run_dir = common.new_run_dir("tests", "topotest")
    print(f"=== phase-3 topology test, datapath={common.DATAPATH}, output in {run_dir}")
    controller = net = None
    try:
        controller = common.start_controller(run_dir)
        net = topo.build_network()
        topo.configure(net)
        state = topo.write_state(net)
        shutil.copy(common.STATE_DIR / "topology.json", run_dir / "topology.json")

        check_controller_log(run_dir)
        check_pingall(net)
        check_offloads(net)
        check_base_rtt(net)
        check_port_stats(net, run_dir, state)
    except Exception as exc:                          # report instead of a traceback wall
        record("test run", False, str(exc))
    finally:
        if net:
            net.stop()
        common.stop_controller(controller)
        common.fix_ownership(run_dir)

    print("\n----- TOPOLOGY TEST SUMMARY -----")
    for name, status, detail in RESULTS:
        print(f"  {name:<34} {status}  {detail}")
    failed = any(status == "FAIL" for _, status, _ in RESULTS)
    print("  => SOME CHECKS FAILED" if failed else "  => ALL PASS")
    print("---------------------------------")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
