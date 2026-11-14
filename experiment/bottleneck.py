"""The bottleneck on rtr-eth1: HTB sets the link rate, a child qdisc is the AQM.

    rtr-eth1  root  1:    htb default 1
              class 1:1   htb rate R ceil R       <- set_rate() changes R
              leaf  10:   pfifo | red | codel     <- the queue under study

Every command runs as `mnexec -a <router pid> tc ...`, so any thread or
process (the monitor thread, the os-ken controller) can use this module
without going through Mininet's per-node shell.

    bn = Bottleneck(router_pid)                 # or Bottleneck.from_state()
    bn.setup("codel", rate_mbit=100, buffer_pkts=830)
    bn.set_rate(10)
    bn.change_codel(interval_ms=25)             # for the improvement experiments
    bn.stats()                                  # backlog, drops, AQM counters
"""
import json
import math
import subprocess
from pathlib import Path

import common

MTU = 1500
AQMS = ("pfifo", "red", "codel")
LEAF = "10:"


def htb_burst(rate_mbit):
    """About 1 ms of traffic, at least two full frames. The tc default (1600 B)
    is too small for timer jitter in a VM and would cap the rate below R."""
    return max(2 * 1514, int(rate_mbit * 1e6 / 8 * 0.001))


def red_params(rate_mbit, buffer_pkts):
    """RED thresholds from the INITIAL rate, then left alone when the rate
    changes, like the ns-2 RED in the paper that only reads initial values.
    min/max = 5/15 ms of queue at that rate, capped to fit inside the buffer."""
    limit = buffer_pkts * MTU
    bytes_per_ms = rate_mbit * 1e6 / 8 / 1000
    max_th = min(int(15 * bytes_per_ms), limit * 3 // 4)
    min_th = min(int(5 * bytes_per_ms), max_th // 3)
    burst = math.ceil((2 * min_th + max_th) / (3 * MTU))     # tc-red(8) guideline
    return {"limit": limit, "min": min_th, "max": max_th, "avpkt": MTU,
            "burst": max(burst, 1), "bandwidth": f"{rate_mbit}mbit",
            "probability": 0.02}


class Bottleneck:
    def __init__(self, router_pid, dev="rtr-eth1"):
        self.pid = router_pid
        self.dev = dev
        self.aqm = None
        self.rate_mbit = None
        self.buffer_pkts = None
        self.codel = {"target_ms": 5, "interval_ms": 100, "limit": None}

    @classmethod
    def from_state(cls, path=None):
        """Build from the topology.json written by experiment/topo.py."""
        state = json.loads(Path(path or common.STATE_DIR / "topology.json").read_text())
        return cls(state["router"]["pid"], state["router"]["bottleneck_if"])

    def _tc(self, *args, check=True):
        cmd = ["mnexec", "-a", str(self.pid), "tc", *map(str, args)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)} failed: {proc.stderr.strip()}")
        return proc.stdout

    # ------------------------------------------------------------ setup
    def setup(self, aqm, rate_mbit, buffer_pkts, target_ms=5, interval_ms=100):
        if aqm not in AQMS:
            raise ValueError(f"aqm must be one of {AQMS}")
        self.aqm, self.rate_mbit, self.buffer_pkts = aqm, rate_mbit, buffer_pkts
        self.codel = {"target_ms": target_ms, "interval_ms": interval_ms, "limit": buffer_pkts}

        burst = htb_burst(rate_mbit)
        self._tc("qdisc", "del", "dev", self.dev, "root", check=False)
        self._tc("qdisc", "add", "dev", self.dev, "root", "handle", "1:", "htb", "default", "1")
        self._tc("class", "add", "dev", self.dev, "parent", "1:", "classid", "1:1", "htb",
                 "rate", f"{rate_mbit}mbit", "ceil", f"{rate_mbit}mbit",
                 "burst", burst, "cburst", burst, "quantum", 1514)
        self._tc("qdisc", "add", "dev", self.dev, "parent", "1:1", "handle", LEAF,
                 *self._leaf_args())

    def _leaf_args(self):
        if self.aqm == "pfifo":
            return ["pfifo", "limit", self.buffer_pkts]
        if self.aqm == "codel":
            c = self.codel
            return ["codel", "limit", c["limit"], "target", f"{c['target_ms']}ms",
                    "interval", f"{c['interval_ms']}ms"]
        p = red_params(self.rate_mbit, self.buffer_pkts)
        return ["red", "limit", p["limit"], "min", p["min"], "max", p["max"],
                "avpkt", p["avpkt"], "burst", p["burst"], "bandwidth", p["bandwidth"],
                "probability", p["probability"], "adaptive"]

    # ------------------------------------------------------------ changes
    def set_rate(self, rate_mbit):
        """Change the link rate; the AQM and its queue are not touched."""
        burst = htb_burst(rate_mbit)
        self._tc("class", "change", "dev", self.dev, "parent", "1:", "classid", "1:1", "htb",
                 "rate", f"{rate_mbit}mbit", "ceil", f"{rate_mbit}mbit",
                 "burst", burst, "cburst", burst, "quantum", 1514)
        self.rate_mbit = rate_mbit

    def change_codel(self, target_ms=None, interval_ms=None, limit=None):
        """Change CoDel parameters on the fly. Lowering `limit` below the
        current queue length makes Linux drop the excess from the head."""
        if self.aqm != "codel":
            raise RuntimeError("change_codel needs aqm='codel'")
        for key, value in (("target_ms", target_ms), ("interval_ms", interval_ms), ("limit", limit)):
            if value is not None:
                self.codel[key] = value
        self._tc("qdisc", "change", "dev", self.dev, "parent", "1:1", "handle", LEAF,
                 *self._leaf_args())

    # ------------------------------------------------------------ statistics
    def stats(self):
        """Counters of the leaf qdisc, e.g. backlog (bytes), qlen, drops, plus
        AQM extras: CoDel ldelay/count/dropping, RED early/pdrop/marked."""
        for qdisc in json.loads(self._tc("-s", "-j", "qdisc", "show", "dev", self.dev) or "[]"):
            if qdisc.get("handle") == LEAF:
                return qdisc
        return {}
