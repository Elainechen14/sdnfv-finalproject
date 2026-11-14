#!/usr/bin/env python3
"""Fig. 7 topology: four senders and a probe host send through one Linux router.

    h1..h4  iperf3 senders                        r1  iperf3 servers, ping target
    h5      ping probe
       |                                           |
       s1 ---- rtr-eth0 [ rtr ] rtr-eth1 --------- s2
               reverse path:     forward bottleneck:
               netem 100 ms      HTB + AQM (bottleneck.py)

Left subnet 10.0.1.0/24 (h1..h5 = .1..5, rtr = .254),
right subnet 10.0.2.0/24 (r1 = .1, rtr = .254).

The bottleneck sits on a plain Linux router instead of an OVS port, so it
behaves the same with the kernel and the userspace OVS datapath. All reverse
traffic (ACKs, ping replies) leaves rtr through rtr-eth0, so one netem there
gives every flow the same 100 ms base RTT.

Interactive use inside the container (make topo):
    python3 experiment/topo.py
"""
import json
import sys
from functools import partial

from mininet.cli import CLI
from mininet.log import info, setLogLevel
from mininet.net import Mininet
from mininet.node import Node, OVSSwitch, RemoteController
from mininet.topo import Topo

import common

SENDERS = ["h1", "h2", "h3", "h4"]
PROBE = "h5"
RECEIVER = "r1"
ROUTER = "rtr"
BOTTLENECK_IF = "rtr-eth1"      # rtr -> s2, forward direction
REVERSE_IF = "rtr-eth0"         # rtr -> s1, ACKs and replies
BASE_RTT_MS = 100


class LinuxRouter(Node):
    """A Mininet node that forwards IPv4 between its interfaces."""

    def config(self, **params):
        super().config(**params)
        self.cmd("sysctl -qw net.ipv4.ip_forward=1")

    def terminate(self):
        self.cmd("sysctl -qw net.ipv4.ip_forward=0")
        super().terminate()


class Fig7Topo(Topo):
    def build(self):
        s1 = self.addSwitch("s1", dpid="0000000000000001")
        s2 = self.addSwitch("s2", dpid="0000000000000002")
        rtr = self.addNode(ROUTER, cls=LinuxRouter, ip="10.0.1.254/24")

        for i, name in enumerate(SENDERS + [PROBE], start=1):
            host = self.addHost(name, ip=f"10.0.1.{i}/24", defaultRoute="via 10.0.1.254")
            self.addLink(host, s1)
        self.addLink(s1, rtr, intfName2=REVERSE_IF, params2={"ip": "10.0.1.254/24"})
        self.addLink(rtr, s2, intfName1=BOTTLENECK_IF, params1={"ip": "10.0.2.254/24"})

        r1 = self.addHost(RECEIVER, ip="10.0.2.1/24", defaultRoute="via 10.0.2.254")
        self.addLink(r1, s2)


def build_network(datapath=common.DATAPATH):
    """Build and start the network; the controller must already be listening."""
    switch = partial(OVSSwitch, protocols="OpenFlow13", datapath=datapath)
    net = Mininet(topo=Fig7Topo(), switch=switch, controller=None,
                  autoSetMacs=True, build=False)
    net.addController("c0", controller=RemoteController,
                      ip="127.0.0.1", port=common.CONTROLLER_PORT)
    net.build()
    net.start()
    if not net.waitConnected(timeout=15):
        raise RuntimeError("switches did not connect to the controller")
    return net


def configure(net):
    """Offloads off on every interface, TCP settings on every host, base RTT.

    tso/gso/gro off: otherwise Linux merges packets into up-to-64 KB chunks and
    the queue no longer holds real 1500-byte packets.
    tx off (checksum offload): the userspace OVS datapath forwards packets
    without filling in TCP checksums, so TCP would silently fail there.
    """
    for node in net.hosts + net.switches:
        for intf in node.intfList():
            if intf.name != "lo":
                node.cmd(f"ethtool -K {intf.name} tso off gso off gro off tx off 2>/dev/null")
    for host in net.hosts:
        if host.name != ROUTER:
            host.cmd("sysctl -qw net.ipv4.tcp_congestion_control=cubic "
                     "net.ipv4.tcp_sack=1 net.ipv4.tcp_ecn=0 "
                     "net.ipv4.tcp_no_metrics_save=1")
    add_reverse_delay(net)


def add_reverse_delay(net, delay_ms=BASE_RTT_MS):
    out = net.get(ROUTER).cmd(
        f"tc qdisc replace dev {REVERSE_IF} root netem delay {delay_ms}ms limit 100000 2>&1")
    if out.strip():
        raise RuntimeError(f"netem on {REVERSE_IF} failed: {out.strip()}")


def describe(net):
    """What the controller and the experiment scripts need to know about this topology."""
    s1, s2, rtr = net.get("s1", "s2", ROUTER)
    s1_intf = s1.connectionsTo(rtr)[0][0]
    s2_intf = s2.connectionsTo(rtr)[0][0]
    return {
        "datapath": common.DATAPATH,
        "base_rtt_ms": BASE_RTT_MS,
        "router": {"name": ROUTER, "pid": rtr.pid,
                   "bottleneck_if": BOTTLENECK_IF, "reverse_if": REVERSE_IF},
        "switches": {
            "s1": {"dpid": int(s1.dpid, 16), "port_to_router": s1.ports[s1_intf]},
            "s2": {"dpid": int(s2.dpid, 16), "port_to_router": s2.ports[s2_intf]},
        },
        # rx on this port = everything the bottleneck sent
        "bottleneck_monitor": {"dpid": int(s2.dpid, 16), "port": s2.ports[s2_intf]},
        "hosts": {h.name: h.IP() for h in net.hosts if h.name != ROUTER},
    }


def write_state(net):
    state = describe(net)
    path = common.STATE_DIR / "topology.json"
    path.write_text(json.dumps(state, indent=2) + "\n")
    return state


def main():
    setLogLevel("info")
    run_dir = common.new_run_dir("tests", "topo")
    controller = common.start_controller(run_dir)
    net = None
    try:
        net = build_network()
        configure(net)
        write_state(net)
        info(f"\n*** Controller log and port statistics: {run_dir}\n"
             f"*** Try:  h5 ping -c 3 r1   (about {BASE_RTT_MS} ms)\n"
             f"***       pingall\n"
             f"***       rtr tc qdisc show\n\n")
        CLI(net)
    finally:
        if net:
            net.stop()
        common.stop_controller(controller)
        common.fix_ownership(run_dir)


if __name__ == "__main__":
    sys.exit(main())
