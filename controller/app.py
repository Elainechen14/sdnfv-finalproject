"""os-ken controller for the Fig. 7 experiments.

* Forwarding: MAC learning on every switch (OpenFlow 1.3). The flows are
  installed during the warm-up pingall, so no packet reaches the controller
  once an experiment is running.
* Monitoring: every SDNFV_POLL_INTERVAL seconds (default 0.2) it asks every
  switch for port statistics and appends one row per port to
  SDNFV_RUN_DIR/port_stats.csv. Rates use the switch's own port uptime as the
  clock, so polling jitter in the controller does not distort them.
* Bottleneck: experiment/topo.py writes SDNFV_STATE_DIR/topology.json. The rx
  rate of the s2 port facing the router equals what the bottleneck sends, i.e.
  the bottleneck's real output rate; the controller logs it every 5 seconds.

Run (the experiment scripts do this for you):
    osken-manager --ofp-tcp-listen-port 6653 controller/app.py
"""
import csv
import json
import os
import time
from pathlib import Path

from os_ken.base import app_manager
from os_ken.controller import ofp_event
from os_ken.controller.handler import (CONFIG_DISPATCHER, DEAD_DISPATCHER,
                                       MAIN_DISPATCHER, set_ev_cls)
from os_ken.lib import hub
from os_ken.lib.packet import ether_types, ethernet, packet
from os_ken.ofproto import ofproto_v1_3

STATE_DIR = Path(os.environ.get("SDNFV_STATE_DIR", "/run/sdnfv"))
RUN_DIR = Path(os.environ.get("SDNFV_RUN_DIR", "/work/results/raw/controller"))
POLL_INTERVAL = float(os.environ.get("SDNFV_POLL_INTERVAL", "0.2"))
SUMMARY_EVERY = 5.0       # seconds between bottleneck log lines

# time = when the controller handled the reply; uptime = the switch's own port
# clock at the moment it read the counters (use it for exact rates).
CSV_HEADER = ["time", "uptime", "dpid", "port", "rx_bytes", "tx_bytes",
              "rx_packets", "tx_packets", "tx_dropped", "rx_mbps", "tx_mbps"]


class Fig7Controller(app_manager.OSKenApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.datapaths = {}            # dpid -> datapath
        self.mac_to_port = {}          # dpid -> {mac: port}
        self.previous = {}             # (dpid, port) -> (uptime, rx_bytes, tx_bytes)
        self.bottleneck = None         # (dpid, port) once topology.json exists
        self.last_summary = 0.0

        RUN_DIR.mkdir(parents=True, exist_ok=True)
        self.csv_file = open(RUN_DIR / "port_stats.csv", "w", newline="")
        self.csv = csv.writer(self.csv_file)
        self.csv.writerow(CSV_HEADER)
        self.csv_file.flush()

        self.logger.info("port statistics every %.2f s -> %s", POLL_INTERVAL,
                         RUN_DIR / "port_stats.csv")
        hub.spawn(self._poll_loop)

    # ------------------------------------------------------------ switches
    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def state_change(self, ev):
        datapath = ev.datapath
        if ev.state == MAIN_DISPATCHER and datapath.id is not None:
            self.datapaths[datapath.id] = datapath
        elif ev.state == DEAD_DISPATCHER and datapath.id in self.datapaths:
            del self.datapaths[datapath.id]
            self.logger.info("switch %d disconnected", datapath.id)

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features(self, ev):
        datapath = ev.msg.datapath
        ofp, parser = datapath.ofproto, datapath.ofproto_parser
        self._add_flow(datapath, 0, parser.OFPMatch(),
                       [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)])
        self.logger.info("switch %d connected", datapath.id)

    def _add_flow(self, datapath, priority, match, actions):
        parser = datapath.ofproto_parser
        instructions = [parser.OFPInstructionActions(
            datapath.ofproto.OFPIT_APPLY_ACTIONS, actions)]
        datapath.send_msg(parser.OFPFlowMod(
            datapath=datapath, priority=priority, match=match,
            instructions=instructions))

    # ------------------------------------------------------------ forwarding
    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        ofp, parser = datapath.ofproto, datapath.ofproto_parser
        in_port = msg.match["in_port"]

        eth = packet.Packet(msg.data).get_protocol(ethernet.ethernet)
        if eth is None or eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return

        table = self.mac_to_port.setdefault(datapath.id, {})
        table[eth.src] = in_port
        out_port = table.get(eth.dst, ofp.OFPP_FLOOD)
        actions = [parser.OFPActionOutput(out_port)]

        if out_port != ofp.OFPP_FLOOD:
            self._add_flow(datapath, 1, parser.OFPMatch(
                in_port=in_port, eth_src=eth.src, eth_dst=eth.dst), actions)

        data = msg.data if msg.buffer_id == ofp.OFP_NO_BUFFER else None
        datapath.send_msg(parser.OFPPacketOut(
            datapath=datapath, buffer_id=msg.buffer_id, in_port=in_port,
            actions=actions, data=data))

    # ------------------------------------------------------------ monitoring
    def _poll_loop(self):
        while True:
            for datapath in list(self.datapaths.values()):
                parser, ofp = datapath.ofproto_parser, datapath.ofproto
                datapath.send_msg(parser.OFPPortStatsRequest(datapath, 0, ofp.OFPP_ANY))
            hub.sleep(POLL_INTERVAL)

    def _load_bottleneck(self):
        path = STATE_DIR / "topology.json"
        if self.bottleneck is None and path.exists():
            try:
                monitor = json.loads(path.read_text())["bottleneck_monitor"]
                self.bottleneck = (monitor["dpid"], monitor["port"])
                self.logger.info("bottleneck output = switch %d port %d", *self.bottleneck)
            except (ValueError, KeyError):
                pass          # file is being written; try again next reply

    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def port_stats_reply(self, ev):
        now = time.monotonic()
        dpid = ev.msg.datapath.id
        max_port = ev.msg.datapath.ofproto.OFPP_MAX
        self._load_bottleneck()

        for stat in ev.msg.body:
            if stat.port_no > max_port:          # skip LOCAL and other reserved ports
                continue
            key = (dpid, stat.port_no)
            uptime = stat.duration_sec + stat.duration_nsec / 1e9
            rx_mbps = tx_mbps = ""
            prev = self.previous.get(key)
            if prev and uptime > prev[0]:
                dt = uptime - prev[0]
                rx_mbps = round((stat.rx_bytes - prev[1]) * 8 / dt / 1e6, 4)
                tx_mbps = round((stat.tx_bytes - prev[2]) * 8 / dt / 1e6, 4)
            self.previous[key] = (uptime, stat.rx_bytes, stat.tx_bytes)

            self.csv.writerow([f"{now:.3f}", f"{uptime:.6f}", dpid, stat.port_no, stat.rx_bytes,
                               stat.tx_bytes, stat.rx_packets, stat.tx_packets,
                               stat.tx_dropped, rx_mbps, tx_mbps])

            if key == self.bottleneck and rx_mbps != "" and now - self.last_summary >= SUMMARY_EVERY:
                self.last_summary = now
                self.logger.info("bottleneck output %.2f Mbps", rx_mbps)
        self.csv_file.flush()
