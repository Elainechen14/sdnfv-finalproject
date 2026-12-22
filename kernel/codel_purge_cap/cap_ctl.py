#!/usr/bin/env python3
"""Notify codel_purge at HTB class 1:1, qdisc handle 10:."""
import argparse
import os
import socket
import struct


def attr(kind, payload):
    size = 4 + len(payload)
    return struct.pack("=HH", size, kind) + payload + bytes((-size) % 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device")
    parser.add_argument("action", choices=["arm", "commit", "cancel", "configure"])
    parser.add_argument("values", type=int, nargs="*")
    args = parser.parse_args()
    index = socket.if_nametoindex(args.device)
    if args.action == "configure":
        if len(args.values) != 3 or not all(0 < v <= 2**32 - 1 for v in args.values):
            parser.error("configure expects target_us limit interval_us")
        options = b"".join(attr(k, struct.pack("=I", v))
                           for k, v in enumerate(args.values, 1))
    else:
        values = [1, 1] if args.action == "cancel" else args.values
        if len(values) != 2 or not all(0 < v < 2**32 for v in values):
            parser.error("arm and commit expect old and new integer rates")
        old, new = values
        if args.action == "arm" and old <= new:
            parser.error("arm requires a rate decrease")
        options = attr(65 if args.action == "arm" else 64,
                       struct.pack("=Q", (old << 32) | new))
    body = struct.pack("=BBHiIII", 0, 0, 0, index, 0x100000, 0x10001, 0)
    body += attr(1, b"codel_purge_cap\0") + attr(2, options)
    # RTM_NEWQDISC with REQUEST | ACK, without CREATE or REPLACE.
    request = struct.pack("=IHHII", 16 + len(body), 36, 5, 1, 0) + body
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE) as sock:
        sock.bind((0, 0))
        sock.settimeout(5)
        sock.sendto(request, (0, 0))
        reply = sock.recv(65536)
    if len(reply) < 20:
        raise RuntimeError("Incomplete Netlink acknowledgement")
    _, kind, _, seq, _ = struct.unpack_from("=IHHII", reply)
    if kind != 2 or seq != 1:
        raise RuntimeError("Unexpected Netlink acknowledgement")
    error, = struct.unpack_from("=i", reply, 16)
    if error:
        raise OSError(-error, os.strerror(-error))


if __name__ == "__main__":
    main()
