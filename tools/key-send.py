#!/usr/bin/env python3
"""Send an evdev key to the phone for hardware UI regression checks.

Usage: key-send.py KEYCODE [VALUE]; without VALUE, send a press and release.
The phone has a 32-bit kernel, so its input_event timestamps use 32-bit longs.
"""
import pathlib
import struct
import subprocess
import sys

code = int(sys.argv[1])
if not 0 <= code <= 0x2FF:
    raise SystemExit("invalid key code")
values = [int(sys.argv[2])] if len(sys.argv) > 2 else [1, 0]
if any(v not in (0, 1, 2) for v in values):
    raise SystemExit("key value must be 0, 1 or 2")
device = 3 if code == 252 else 1 if code in (114, 115, 116, 212) else 2
events = b"".join(
    struct.pack("<IIHHi", 0, 0, kind, key, value)
    for v in values for kind, key, value in ((1, code, v), (0, 0, 0))
)
flip = pathlib.Path(__file__).resolve().with_name("flip")
raise SystemExit(subprocess.run(
    [str(flip), "ssh", f"cat > /dev/input/event{device}"], input=events
).returncode)
