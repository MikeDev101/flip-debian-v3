#!/usr/bin/env python3
"""Run the Settings navigation journey on the connected Debian handset.

Uses the real evdev and framebuffer paths. Starts and ends on Home, with only
the Menu and Settings pages opened. Reports no framebuffer contents.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time

TOOLS = Path(__file__).resolve().parents[1]


def load_sibling(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


radio = load_sibling("radio_check", TOOLS / "radio-recovery-check.py")
fb = load_sibling("framebuffer", TOOLS / "fb2png.py")
DOWN, UP, END = 108, 103, 116
# Menu, focus Settings, open Settings.
SETTINGS = (28, 7, 28)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


INPUT = r"""
from pathlib import Path
import os,struct,time

def guard():
    if Path('/proc/sys/kernel/random/boot_id').read_text().strip() != boot_id:
        raise SystemExit('Boot changed')
    calls=Path('/run/flip-modem.sock.calls').read_text().splitlines()
    if len(calls)!=2 or calls[1]!='+FLIPCALL: idle':
        raise SystemExit('Call arrived during navigation')
    if int(Path('/sys/class/leds/lcd-backlight/brightness').read_text()) <= 0:
        raise SystemExit('Display blanked')

record=struct.Struct('<IIHHi')
def send(fd,key,value):
    packet=record.pack(0,0,1,key,value)+record.pack(0,0,0,0,0)
    if os.write(fd,packet)!=len(packet):
        raise OSError('Partial key event')
for key,hold_ms,settle_ms in steps:
    guard()
    fd=os.open('/dev/input/event1' if key==116 else '/dev/input/event2',os.O_WRONLY|os.O_CLOEXEC)
    try:
        send(fd,key,1)
        if hold_ms:
            time.sleep(hold_ms/1000)
    finally:
        try:
            send(fd,key,0)
        finally:
            os.close(fd)
    time.sleep(settle_ms/1000)
"""


def act(boot_id, steps):
    result = radio.remote(f"boot_id={boot_id!r}\nsteps={steps!r}\n" + INPUT, timeout=12)
    require(result.returncode == 0, result.stderr.strip() or "Key input failed")


def taps(boot_id, *keys):
    act(boot_id, [(key, 0, 230) for key in keys])


def fingerprint(home=False):
    result = subprocess.run(
        [str(TOOLS / "flip"), "ssh", "/usr/local/bin/fbkeys info /dev/fb0 && cat /dev/fb0"],
        capture_output=True, timeout=10, check=True,
    )
    meta, _, data = result.stdout.partition(b"\n")
    info = fb.parse(meta.decode("ascii"))
    require((info["xres"], info["yres"], info["bpp"]) == (240, 320, 32), "Unexpected framebuffer geometry")
    stride = info["line"]
    origin = info["yoff"] * stride + info["xoff"] * 4
    require(stride >= 960 and origin >= 0 and len(data) >= origin + 319 * stride + 960,
            "Incomplete framebuffer")
    digest = hashlib.sha256()
    # Home has its own clock and date in the centre. Compare stable chrome
    # there, and keep comparing the list content on Settings pages.
    rows = (*range(18, 76), *range(289, 320)) if home else range(18, 320)
    for y in rows:
        start = origin + y * stride
        digest.update(data[start:start + 224 * 4])
    return digest.digest()


def journey(before):
    boot_id = before["boot_id"]
    try:
        taps(boot_id, END)
        home = fingerprint(home=True)
        taps(boot_id, *SETTINGS)
        top = fingerprint()
        require(top != home, "Settings did not open")
        taps(boot_id, UP)
        require(fingerprint() == top, "Up wrapped at the first row")
        taps(boot_id, *([DOWN] * 11))
        bottom = fingerprint()
        require(bottom != top, "Individual presses did not reach a distinct final row")
        taps(boot_id, DOWN)
        require(fingerprint() == bottom, "Down wrapped at the last row")
        taps(boot_id, UP)
        require(fingerprint() != bottom, "Up from the final row did not move")
        taps(boot_id, END, *SETTINGS)
        require(fingerprint() == top, "Reopening Settings did not restore its start")
        act(boot_id, [(DOWN, 2400, 350)])
        require(fingerprint() == bottom, "A 2.4 s hold did not reach the same row as individual presses")
        act(boot_id, [(DOWN, 700, 350)])
        require(fingerprint() == bottom, "A second hold moved past the final row")
    finally:
        # The remote guard refuses input if a call is arriving or the handset rebooted.
        taps(boot_id, END)
    require(fingerprint(home=True) == home, "End did not return to Home")
    after = radio.snapshot()
    require(after and after["boot_id"] == boot_id and after["radio"] == before["radio"] and
            not radio.readiness_errors(after, before), "Radio readiness changed during the journey")
    return {
        "journey": "settings-navigation",
        "passed": True,
        "native_framebuffer": True,
        "tap_reference_steps": 11,
        "hold_ms": [2400, 700],
        "top_and_bottom_stop": True,
        "hold_matches_taps": True,
        "up_from_last_moves": True,
        "end_returns_home": True,
        "same_boot_and_radio": True,
    }


if __name__ == "__main__":
    try:
        state = radio.snapshot()
        require(state and state["gui"] and state["calls_idle"] and state["quiet"] and state["screen"] > 0 and
                not radio.readiness_errors(state), "Journey needs a ready, quiet, idle handset with the display on")
        print(json.dumps(journey(state)))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Navigation journey failed: {error}", file=sys.stderr)
        sys.exit(1)
