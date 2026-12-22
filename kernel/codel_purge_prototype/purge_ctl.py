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
    parser.add_argument("old", type=int)
    parser.add_argument("new", type=int)
    args = parser.parse_args()
    if not all(0 < rate < 2**32 for rate in (args.old, args.new)):
        parser.error("use positive integer rates in the same units")
    index = socket.if_nametoindex(args.device)
    rates = (args.old << 32) | args.new
    options = attr(64, struct.pack("=Q", rates))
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
