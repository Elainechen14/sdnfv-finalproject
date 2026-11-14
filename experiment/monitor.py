"""Measurements: the bottleneck queue (sampled every 100 ms) and the
bottleneck output rate seen by the controller's port statistics.

All timestamps use time.monotonic() (CLOCK_MONOTONIC). The runner, this
monitor and the controller run on the same kernel, so their timestamps line
up. The wall clock is NOT used: in WSL2 it can be stepped by several seconds
while an experiment runs (Hyper-V time sync and systemd-timesyncd can fight).
ClockWatch records when that happens.
"""
import csv
import statistics
import threading
import time


class ClockWatch(threading.Thread):
    """Logs (monotonic, wall) pairs to clock.csv and notes wall-clock steps.
    The experiment does not depend on the wall clock; this is for the record
    and for converting ping -D timestamps (wall clock) to monotonic time."""

    def __init__(self, out_csv, interval=0.5, threshold=0.2):
        super().__init__(daemon=True)
        self.out_csv = out_csv
        self.interval = interval
        self.threshold = threshold
        self.steps = []                  # (monotonic time, seconds the wall clock jumped)
        self._halt = threading.Event()

    def run(self):
        with open(self.out_csv, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["monotonic", "wall"])
            last_mono, last_wall = time.monotonic(), time.time()
            writer.writerow([f"{last_mono:.3f}", f"{last_wall:.3f}"])
            while not self._halt.wait(self.interval):
                mono, wall = time.monotonic(), time.time()
                writer.writerow([f"{mono:.3f}", f"{wall:.3f}"])
                f.flush()
                step = (wall - last_wall) - (mono - last_mono)
                if abs(step) > self.threshold:
                    self.steps.append((mono, step))
                last_mono, last_wall = mono, wall

    def stop(self):
        self._halt.set()
        self.join(timeout=5)

QUEUE_FIELDS = ["time", "rate_mbit", "sent_bytes", "backlog_bytes", "qlen", "drops",
                "delay_ms", "codel_ldelay_ms", "codel_count", "codel_dropping",
                "red_early", "red_pdrop"]


class QueueMonitor(threading.Thread):
    """Samples the leaf qdisc and writes one CSV row per sample.

    delay_ms = backlog * 8 / current rate: the time a packet arriving now
    would wait. For a FIFO served at a constant rate this is the queueing
    delay; it works the same way for pfifo, RED and CoDel. CoDel also reports
    the measured sojourn time of the last dequeued packet (codel_ldelay_ms).
    sent_bytes is the qdisc's own counter of bytes it has sent, i.e. the
    bottleneck output measured at the router, independent of the controller.
    """

    def __init__(self, bottleneck, out_csv, interval=0.1):
        super().__init__(daemon=True)
        self.bottleneck = bottleneck
        self.out_csv = out_csv
        self.interval = interval
        self._halt = threading.Event()   # not _stop: Thread uses that name

    def run(self):
        with open(self.out_csv, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(QUEUE_FIELDS)
            next_at = time.monotonic()
            while not self._halt.is_set():
                rate = self.bottleneck.rate_mbit
                before = time.monotonic()
                try:
                    s = self.bottleneck.stats()
                except Exception:                    # router gone while stopping
                    break
                now = (before + time.monotonic()) / 2     # tc takes a few ms
                backlog = s.get("backlog", 0)
                ldelay = s.get("ldelay")
                writer.writerow([
                    f"{now:.3f}", rate, s.get("bytes", 0), backlog,
                    s.get("qlen", 0), s.get("drops", 0),
                    round(backlog * 8 / (rate * 1e6) * 1000, 3) if rate else "",
                    round(ldelay / 1000, 3) if ldelay is not None else "",
                    s.get("count", ""), int(bool(s.get("dropping", False))) if "count" in s else "",
                    s.get("early", ""), s.get("pdrop", ""),
                ])
                f.flush()
                next_at += self.interval
                time.sleep(max(0, next_at - time.monotonic()))

    def stop(self):
        self._halt.set()
        self.join(timeout=5)


def queue_rows(path, t_start, t_end):
    with open(path) as f:
        return [row for row in csv.DictReader(f) if t_start <= float(row["time"]) <= t_end]


def median_delay_ms(path, t_start, t_end):
    values = [float(r["delay_ms"]) for r in queue_rows(path, t_start, t_end) if r["delay_ms"]]
    return statistics.median(values) if values else None


def bottleneck_rate_mbps(port_stats_csv, state, t_start, t_end):
    """Mean bottleneck output rate from the controller's port statistics."""
    dpid = state["bottleneck_monitor"]["dpid"]
    port = state["bottleneck_monitor"]["port"]
    with open(port_stats_csv) as f:
        rates = [float(row["rx_mbps"]) for row in csv.DictReader(f)
                 if int(row["dpid"]) == dpid and int(row["port"]) == port
                 and row["rx_mbps"] and t_start <= float(row["time"]) <= t_end]
    return statistics.mean(rates) if rates else None


def router_throughput_mbps(queue_csv, t_start, t_end):
    """Average bottleneck output from the qdisc's sent-bytes counter, timed by
    the monitor itself (does not depend on the controller)."""
    rows = [r for r in queue_rows(queue_csv, t_start, t_end) if r["sent_bytes"]]
    if len(rows) < 2:
        return None
    t0, t1 = float(rows[0]["time"]), float(rows[-1]["time"])
    sent = int(rows[-1]["sent_bytes"]) - int(rows[0]["sent_bytes"])
    return sent * 8 / (t1 - t0) / 1e6 if t1 > t0 else None


def _bottleneck_counters(port_stats_csv, state, t_start, t_end):
    """(controller time, switch uptime, rx_bytes) of the bottleneck port."""
    dpid = state["bottleneck_monitor"]["dpid"]
    port = state["bottleneck_monitor"]["port"]
    with open(port_stats_csv) as f:
        return [(float(row["time"]), float(row["uptime"]), int(row["rx_bytes"]))
                for row in csv.DictReader(f)
                if int(row["dpid"]) == dpid and int(row["port"]) == port
                and t_start <= float(row["time"]) <= t_end]


def bottleneck_bytes(port_stats_csv, state, t_start, t_end):
    """Bytes the bottleneck delivered between t_start and t_end (rx counter delta)."""
    c = _bottleneck_counters(port_stats_csv, state, t_start, t_end)
    return c[-1][2] - c[0][2] if len(c) > 1 else 0


def bottleneck_throughput_mbps(port_stats_csv, state, t_start, t_end):
    """Average output rate from the controller's port statistics: byte counter
    delta divided by the switch's own clock, so a reply the controller handled
    late cannot inflate the rate."""
    c = _bottleneck_counters(port_stats_csv, state, t_start, t_end)
    if len(c) < 2 or c[-1][1] <= c[0][1]:
        return None
    return (c[-1][2] - c[0][2]) * 8 / (c[-1][1] - c[0][1]) / 1e6


def cpu_times():
    """(busy, total) jiffies of the whole machine, for a CPU-load estimate."""
    with open("/proc/stat") as f:
        values = [int(v) for v in f.readline().split()[1:]]
    idle = values[3] + values[4]                     # idle + iowait
    return sum(values) - idle, sum(values)


def cpu_busy_percent(before, after):
    busy, total = after[0] - before[0], after[1] - before[1]
    return 100.0 * busy / total if total else 0.0
