#!/usr/bin/python3 -B
"""Every hardware button, checked by pressing it. Run ON THE PHONE as root; read-only (it only listens).

    check-keys.py [seconds]        default 90: press every button once, open and close the lid, then wait

Prints each expected button as it is first seen, then the ones never seen and any unexpected code.
Exit status = number of expected buttons that produced nothing. It listens beside the interface, so the
presses also act on the phone: start from the Home screen and ignore what opens.
"""
import glob
import os
import select
import struct
import sys
import time

EXPECTED = {
    139: "left softkey", 48: "right softkey", 28: "OK", 158: "Back / Clear", 103: "Up", 108: "Down", 105: "Left",
    106: "Right", 231: "Call", 116: "End / Power", 30: "Messages", 138: "Contacts", 212: "Camera", 115: "Volume up",
    114: "Volume down", 522: "*", 523: "#", 11: "0", **{1 + n: str(n) for n in range(1, 10)},
}
LID = 252
EVENT = struct.Struct("llHHi")          # struct input_event on this 32-bit userland (and on 64-bit hosts)
EV_KEY, EV_SW = 1, 5


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    devices = {}
    for path in sorted(glob.glob(os.environ.get("FLIP_INPUT_GLOB", "/dev/input/event*"))):
        try: devices[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
        except OSError: pass
    if not devices:
        print("FAIL no input devices could be opened"); return 99
    seen, other, lid = {}, {}, set()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not (len(seen) == len(EXPECTED) and lid == {0, 1}):
        ready, _, _ = select.select(list(devices), [], [], 0.5)
        for fd in ready:
            try: data = os.read(fd, EVENT.size * 64)
            except OSError: continue
            for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, kind, code, value = EVENT.unpack_from(data, offset)
                if (kind == EV_SW and code == 0) or (kind == EV_KEY and code == LID):   # SW_LID only: a headset switch is not the lid
                    if value in (0, 1) and value not in lid:
                        lid.add(value); print(f"PASS  lid {'closed' if value else 'open'}  ({devices[fd]})", flush=True)
                elif kind == EV_KEY and value == 1:
                    if code in EXPECTED and code not in seen:
                        seen[code] = devices[fd]; print(f"PASS  {EXPECTED[code]:<14} code {code}  ({devices[fd]})", flush=True)
                    elif code not in EXPECTED and code not in other:
                        other[code] = devices[fd]; print(f"INFO  unexpected code {code}  ({devices[fd]})", flush=True)
    missing = [name for code, name in EXPECTED.items() if code not in seen]
    for name in missing: print(f"FAIL  {name}: no event")
    if lid != {0, 1}: print("FAIL  lid: open and close were not both seen"); missing.append("lid")
    print(f"{len(seen)}/{len(EXPECTED)} buttons, lid {'ok' if lid == {0, 1} else 'incomplete'}, {len(other)} unexpected code(s)")
    return len(missing)


if __name__ == "__main__":
    sys.exit(main())
