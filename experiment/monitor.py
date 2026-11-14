"""Measurements: the bottleneck queue (sampled every 100 ms) and the
bottleneck output rate seen by the controller's port statistics."""
import csv
import statistics
import threading
import time

QUEUE_FIELDS = ["time", "rate_mbit", "backlog_bytes", "qlen", "drops", "delay_ms",
                "codel_ldelay_ms", "codel_count", "codel_dropping",
                "red_early", "red_pdrop"]


class QueueMonitor(threading.Thread):
    """Samples the leaf qdisc and writes one CSV row per sample.

    delay_ms = backlog * 8 / current rate: the time a packet arriving now
    would wait. For a FIFO served at a constant rate this is the queueing
    delay; it works the same way for pfifo, RED and CoDel. CoDel also reports
    the measured sojourn time of the last dequeued packet (codel_ldelay_ms).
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
            next_at = time.time()
            while not self._halt.is_set():
                now = time.time()
                rate = self.bottleneck.rate_mbit
                try:
                    s = self.bottleneck.stats()
                except Exception:                    # router gone while stopping
                    break
                backlog = s.get("backlog", 0)
                ldelay = s.get("ldelay")
                writer.writerow([
                    f"{now:.3f}", rate, backlog, s.get("qlen", 0), s.get("drops", 0),
                    round(backlog * 8 / (rate * 1e6) * 1000, 3) if rate else "",
                    round(ldelay / 1000, 3) if ldelay is not None else "",
                    s.get("count", ""), int(bool(s.get("dropping", False))) if "count" in s else "",
                    s.get("early", ""), s.get("pdrop", ""),
                ])
                f.flush()
                next_at += self.interval
                time.sleep(max(0, next_at - time.time()))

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


def cpu_times():
    """(busy, total) jiffies of the whole machine, for a CPU-load estimate."""
    with open("/proc/stat") as f:
        values = [int(v) for v in f.readline().split()[1:]]
    idle = values[3] + values[4]                     # idle + iowait
    return sum(values) - idle, sum(values)


def cpu_busy_percent(before, after):
    busy, total = after[0] - before[0], after[1] - before[1]
    return 100.0 * busy / total if total else 0.0
