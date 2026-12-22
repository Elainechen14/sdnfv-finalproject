#!/usr/bin/env bash
set -euo pipefail

ctl="$PWD/kernel/codel_purge_cap/cap_ctl.py"
[[ -r "$ctl" ]] || { echo "Run from the Ubuntu project root: $ctl is missing" >&2; exit 1; }
ns="purge-cap-$$"
dev="pi$$"
sudo ip netns add "$ns"
trap 'sudo ip netns del "$ns"' EXIT
sudo ip -n "$ns" link add "$dev" type veth peer name peer0
sudo ip -n "$ns" link set peer0 address 02:00:00:00:00:02 up
sudo ip -n "$ns" link set "$dev" up
sudo ip -n "$ns" addr add 192.0.2.1/24 dev "$dev"
sudo ip -n "$ns" neigh replace 192.0.2.2 lladdr 02:00:00:00:00:02 nud permanent dev "$dev"
tc_ns() { sudo ip netns exec "$ns" tc "$@"; }
tc_ns qdisc add dev "$dev" root handle 1: htb default 1
tc_ns class add dev "$dev" parent 1: classid 1:1 htb rate 2mbit ceil 2mbit quantum 1514
tc_ns qdisc add dev "$dev" parent 1:1 handle 10: codel_purge_cap

sudo ip netns exec "$ns" python3 "$ctl" "$dev" configure 10000000 830 100000

sudo ip netns exec "$ns" python3 - "$dev" "$ctl" <<'PY'
import socket
import subprocess
import sys
import time

dev, ctl = sys.argv[1:]
with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)) as capture, \
     socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    capture.bind(("peer0", 0))
    capture.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1048576)

    def send(ids):
        for seq in ids:
            sender.sendto(seq.to_bytes(4, "big") + bytes(1396), ("192.0.2.2", 9000))

    send(range(120))
    subprocess.run([sys.executable, ctl, dev, "arm", "2", "1"], check=True)
    subprocess.run(["tc", "class", "change", "dev", dev, "parent", "1:",
                    "classid", "1:1", "htb", "rate", "1mbit", "ceil", "1mbit",
                    "quantum", "1514"], check=True)
    subprocess.run([sys.executable, ctl, dev, "commit", "2", "1"], check=True)
    start = time.monotonic()
    send(range(1000, 1010))
    print(f"New batch monotonic: {start:.6f} to {time.monotonic():.6f}", flush=True)

    # Sustain arrivals past the expected 500 ms hold to observe release.
    for seq in range(2000, 3600):
        send([seq])
        time.sleep(0.001)

    seen = set()
    deadline = time.monotonic() + 3
    while (remaining := deadline - time.monotonic()) > 0:
        capture.settimeout(remaining)
        try:
            frame = capture.recv(65535)
        except socket.timeout:
            break
        if len(frame) < 46 or frame[12:14] != bytes.fromhex("0800") or frame[23] != 17:
            continue
        udp = 14 + (frame[14] & 15) * 4
        if len(frame) >= udp + 12 and int.from_bytes(frame[udp+2:udp+4], "big") == 9000:
            seen.add(int.from_bytes(frame[udp+8:udp+12], "big"))
    print("Old IDs received:", sorted(seen.intersection(range(120))))
    print("New IDs received:", sorted(seen.intersection(range(1000, 1010))))
    print("New IDs missing:", sorted(set(range(1000, 1010)) - seen))
PY

sudo dmesg | grep -E "codel_purge_cap (arm|commit|execute|release) dev=$dev " || true
tc_ns -s qdisc show dev "$dev"
