#!/usr/bin/env python3
"""Say what a stock-RIL data failure line means: network reject or a local modem refusal.

  cme_cause.py [FILE ...]      (or log text on stdin)

Reads lines containing "CME CAUSE: <hex>" (RmcDcCommon convertFailCauseToRilStandard prints the modem's
+CME ERROR value in hexadecimal) and prints one classified line each. Table and evidence:
docs/telephony/default-data-modem-refusal.md (static trace of the modem image; not confirmed by a modem trace).
Read-only: no device access. Exit status 0 when at least one line was classified, 1 when none was found."""
import re
import sys

LOCAL = {
    4609: "no refusal (granted)",
    4641: "LOCAL: blocked by the stored result of an earlier network reject #33; no request was sent",
    4673: "LOCAL: access not granted (cause-65 rule)",
    4808: "LOCAL: access control list (ACL) refuses LTE access",
    4809: "LOCAL: access control list (ACL) refuses LTE access",
    4866: "LOCAL: Verizon APN table: APN not present (byte-exact compare) or its entry is disabled",
    4867: "LOCAL: Verizon APN table: a change of this entry is pending",
    4868: "LOCAL: Verizon attach-APN availability (condition not read in detail)",
    4876: "LOCAL: Verizon class 1 and class 2 APNs must both be present and enabled (or ACL for class 1/2)",
    4877: "LOCAL: Verizon wait time not expired (condition not read in detail)",
    4878: "LOCAL: Verizon connection count exceeded (condition not read in detail)",
    4880: "LOCAL: Verizon attach-APN availability (condition not read in detail)",
    4881: "LOCAL: Verizon one-APN-one-PDN: APN already in use",
    5891: "LOCAL: modem data manager blocked the activation by its per-APN retry / T3346 back-off rule; no request was sent",
    5892: "LOCAL: modem data manager could not reuse an existing or attach PDN (address type does not match)",
    5893: "LOCAL: modem data manager blocked the activation while the initial attach is in progress",
    5894: "LOCAL: modem data manager could not reuse the attach PDN (it is being deactivated)",
    5752: "LOCAL: data-settings gate (mod_d2am_is_pdn_allowed: data switch / roaming / default-data SIM)",
}
LINE = re.compile(r"CME CAUSE: ?([0-9A-Fa-f]{1,8})\b")


def classify(value):
    """value: the modem's +CME ERROR number. Returns (ril_cause or None, text)."""
    if 0xC01 <= value <= 0xC71:
        return value - 0xC00, "network reject (2G/3G SM cause #%d), raw cause passed through" % (value - 0xC00)
    if 0xD01 <= value <= 0xDFE:
        return value - 0xD00, "network reject (LTE ESM cause #%d), raw cause passed through" % (value - 0xD00)
    if value in LOCAL:
        ril = value - 0x1200 if 0x1201 <= value <= 0x12C8 else None
        return ril, LOCAL[value]
    if 0x1201 <= value <= 0x12C8:
        return value - 0x1200, "LOCAL: modem PDN manager cause %d (not in the traced table)" % value
    if value == 133:
        return 33, ("NETWORK: reject cause #33 (requested service option not subscribed); the modem builds this "
                    "value only from a cause decoded out of a network message")
    if 101 <= value <= 199:
        return value - 100, "3GPP cause #%d as converted by the modem (its source was traced only for 133)" % (value - 100)
    if 2602 <= value <= 12287:
        return None, "LOCAL or internal: modem cause %d passed through unchanged (not in the traced table)" % value
    return None, "not a data failure cause this table knows"


def main(argv):
    texts = [open(name, errors="replace").read() for name in argv] if argv else [sys.stdin.read()]
    found = 0
    for text in texts:
        for match in LINE.finditer(text):
            value = int(match.group(1), 16)
            ril, meaning = classify(value)
            print("CME CAUSE %s = %d: %s%s" % (match.group(1).upper(), value, meaning,
                                              "" if ril is None else " [RIL cause %d]" % ril))
            found += 1
    if not found:
        print("no 'CME CAUSE:' line found", file=sys.stderr)
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
