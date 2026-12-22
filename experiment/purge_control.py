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
    sub = parser.add_subparsers(dest="command", required=True)
    rate = sub.add_parser("rate")
    rate.add_argument("old", type=int)
    rate.add_argument("new", type=int)
    cfg = sub.add_parser("configure")
    cfg.add_argument("target", type=int)
    cfg.add_argument("limit", type=int)
    cfg.add_argument("interval", type=int)
    args = parser.parse_args()
    index = socket.if_nametoindex(args.device)
    if args.command == "rate":
        if not all(0 < rate < 2**32 for rate in (args.old, args.new)):
            parser.error("use positive integer rates in the same units")
        options = attr(64, struct.pack("=Q", (args.old << 32) | args.new))
    else:
        options = b"".join(attr(kind, struct.pack("=I", value))
                           for kind, value in ((1, args.target * 1000),
                                               (2, args.limit),
                                               (3, args.interval * 1000)))
    body = struct.pack("=BBHiIII", 0, 0, 0, index, 0x100000, 0x10001, 0)
    body += attr(1, b"codel_purge\0") + attr(2, options)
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
