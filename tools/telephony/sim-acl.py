#!/usr/bin/python3 -B
"""Decode USIM EF_UST (6F38) service 35 and EF_ACL (6F57), 3GPP TS 31.102 4.2.48.

usage: sim-acl.py UST_HEX ACL_HEX
EF_ACL: byte 1 = number of APNs, then TLVs tag 'DD', length, APN in DNS label
format (length-prefixed labels). A zero-length 'DD 00' entry = "network provided
APN" (attach with an empty APN is allowed).
"""
import sys


def ust_service(ust_hex, n):
    b = bytes.fromhex(ust_hex)
    i, bit = divmod(n - 1, 8)
    return i < len(b) and bool(b[i] >> bit & 1)


def acl_apns(acl_hex):
    b = bytes.fromhex(acl_hex)
    if not b:
        return []
    count, out, i = b[0], [], 1
    while i + 1 < len(b) and len(out) < count:
        tag, ln = b[i], b[i + 1]
        if tag != 0xDD:
            break
        raw = b[i + 2:i + 2 + ln]
        labels, j = [], 0
        while j < len(raw):
            n = raw[j]
            labels.append(raw[j + 1:j + 1 + n].decode("ascii", "replace"))
            j += 1 + n
        out.append(".".join(labels))      # "" = network-provided APN
        i += 2 + ln
    return out


if __name__ == "__main__":
    ust, acl = sys.argv[1], sys.argv[2]
    print("UST service 35 (APN Control List) enabled:", ust_service(ust, 35))
    for a in acl_apns(acl):
        print("ACL APN:", repr(a) if a else "<network provided APN>")
