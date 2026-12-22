"""The bottleneck on rtr-eth1: HTB sets the link rate, a child qdisc is the AQM.

    rtr-eth1  root  1:    htb default 1
              class 1:1   htb rate R ceil R       <- set_rate() changes R
              leaf  10:   pfifo | red | codel     <- the queue under study

Every command runs as `mnexec -a <router pid> tc ...`, so the queue monitor
thread can use this module without going through Mininet's per-node shell.

    bn = Bottleneck(router_pid)
    bn.setup("codel", rate_mbit=100, buffer_pkts=830)
    bn.set_rate(10)
    bn.stats()                                  # backlog, drops, AQM counters
"""
import json
import math
import re
import subprocess
import sys
from pathlib import Path

MTU = 1500
AQMS = ("pfifo", "red", "codel", "codel_purge", "codel_purge_cap")
PURGE_CONTROL = Path(__file__).with_name("purge_control.py")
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
        if aqm == "codel_purge":
            self._purge_control("configure", target_ms, buffer_pkts, interval_ms)
        if aqm == "codel_purge_cap":
            self.cap_control("configure", round(target_ms * 1000), buffer_pkts,
                             round(interval_ms * 1000))

    def _purge_control(self, *args):
        subprocess.run(["mnexec", "-a", str(self.pid), sys.executable,
                        str(PURGE_CONTROL), self.dev, *map(str, args)], check=True)

    def cap_control(self, *args):
        tool = Path(__file__).with_name("cap_control.py")
        subprocess.run(["mnexec", "-a", str(self.pid), sys.executable,
                        str(tool), self.dev, *map(str, args)], check=True)

    def notify_purge(self, old_rate, new_rate):
        self._purge_control("rate", old_rate, new_rate)

    def _leaf_args(self):
        if self.aqm == "pfifo":
            return ["pfifo", "limit", self.buffer_pkts]
        if self.aqm in ("codel_purge", "codel_purge_cap"):
            return [self.aqm]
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

    def applied_rate(self):
        """The rate tc reports for class 1:1 right now, e.g. '1Mbit'."""
        out = self._tc("class", "show", "dev", self.dev, "classid", "1:1", check=False)
        match = re.search(r"\brate (\S+)", out)
        return match.group(1) if match else ""

    # ------------------------------------------------------------ statistics
    def stats(self):
        """Counters of the leaf qdisc, e.g. backlog (bytes), qlen, drops, plus
        AQM extras: CoDel ldelay/count/dropping, RED early/pdrop/marked."""
        if self.aqm in ("codel_purge", "codel_purge_cap"):
            report = self._tc("-s", "qdisc", "show", "dev", self.dev)
            leaf = re.search(
                rf"^qdisc {re.escape(self.aqm)} {re.escape(LEAF)}(?:[ \t]|$)[^\n]*\n"
                r"(?P<counters>(?:[ \t]+[^\n]*\n?)*)",
                report, re.MULTILINE,
            )
            counters = leaf["counters"] if leaf else ""
            sent = re.search(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+)", counters)
            backlog = re.search(r"backlog (\d+(?:\.\d+)?)([KMG]?)b (\d+)p",
                                counters, re.IGNORECASE)
            if not sent or not backlog:
                raise RuntimeError(f"Cannot read codel_purge statistics: {report!r}")
            scale = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}
            return {
                "kind": self.aqm, "handle": LEAF,
                "bytes": int(sent[1]), "packets": int(sent[2]), "drops": int(sent[3]),
                "backlog": round(float(backlog[1]) * scale[backlog[2].upper()]),
                "qlen": int(backlog[3]),
            }
        for qdisc in json.loads(self._tc("-s", "-j", "qdisc", "show", "dev", self.dev) or "[]"):
            if qdisc.get("handle") == LEAF:
                return qdisc
        return {}
