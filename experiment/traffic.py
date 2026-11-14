"""iperf3 traffic: one long-lived TCP flow per sender (the paper's "FTP" flows)."""
import json
import subprocess
import time

BASE_PORT = 5201


def start_servers(receiver, count, base_port=BASE_PORT):
    """One iperf3 server per flow (a server handles one client at a time)."""
    for i in range(count):
        receiver.cmd(f"iperf3 -s -D -p {base_port + i}")
    time.sleep(0.5)


def stop_servers(receiver):
    receiver.cmd("pkill -f 'iperf3 -s' 2>/dev/null")


def start_clients(senders, receiver_ip, duration, run_dir, tag="", base_port=BASE_PORT):
    """Start one CUBIC flow per sender; per-second JSON goes to
    run_dir/iperf_<host>.json, or iperf_<tag>_<host>.json when a test runs
    several phases in one folder. Returns the client processes."""
    procs = []
    for i, host in enumerate(senders):
        log = run_dir / (f"iperf_{tag}_{host.name}.json" if tag else f"iperf_{host.name}.json")
        procs.append(host.popen(
            ["iperf3", "-c", receiver_ip, "-p", str(base_port + i),
             "-t", str(int(duration)), "-i", "1", "-C", "cubic", "-J", "--logfile", str(log)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    return procs


def wait_clients(procs, timeout):
    deadline = time.monotonic() + timeout
    for proc in procs:
        try:
            proc.wait(timeout=max(1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()


def received_mbps(path):
    """Average receive rate of one iperf3 JSON log, or None if it failed."""
    try:
        data = json.loads(path.read_text())
        return data["end"]["sum_received"]["bits_per_second"] / 1e6
    except (OSError, ValueError, KeyError):
        return None
