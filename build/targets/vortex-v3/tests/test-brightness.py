#!/usr/bin/env python3
"""Settings > Display > Brightness on the phone, by its own keys:  test-brightness.py SNAPSHOT [PICTURES]

SNAPSHOT: tests/drm-snapshot.c built for arm64. The interface is restarted first, so that it starts from Home. Each of
the eight steps must reach the backlight and the saved setting, the lowest must stay lit, and the level must survive the screen going dark,
a wake and a restart of the interface. The setting found is put back by the same keys. The lid must be open.
PICTURES: a directory for the Display page at its lowest, a middle and its highest step (nothing private on it).
"""
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

ADB = ["adb", "-s", os.environ.get("VORTEX_ADB_SERIAL", "VORTEXV3-DIAG")]
LIGHT = "/sys/class/backlight/inner-lcd-backlight/"
LEFT, RIGHT, OK, DOWN, SIX, END = 105, 106, 28, 108, 7, 194          # KEY_F24 is End/power, on the PMIC's device
SHOT = "/run/brightness-snapshot"


def shell(command):
    return subprocess.run(ADB + ["shell", command], check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def press(*codes):
    for code in codes:
        for down in (1, 0):
            events = struct.pack("<qqHHi", 0, 0, 1, code, down) + struct.pack("<qqHHi", 0, 0, 0, 0, 0)
            octal = "".join("\\%03o" % byte for byte in events)
            shell("printf '%s' > /dev/input/event%d" % (octal, 0 if code == END else 1))
        time.sleep(0.3)


def state():
    """(level asked for, bl_power, saved setting)"""
    level, power, saved = shell("cat %sbrightness %sbl_power /etc/flip/brightness" % (LIGHT, LIGHT)).split()
    return int(level), int(power), int(saved)


def expect(what, got, want):
    print("%s %s: %s" % ("ok  " if got == want else "FAIL", what, got))
    if got != want:
        sys.exit("expected %s" % (want,))


def open_display():
    shell("systemctl reset-failed flip-ui; systemctl restart flip-ui")   # its start limit is five in two minutes
    time.sleep(4)
    press(OK, SIX, OK, DOWN, DOWN, DOWN, DOWN, OK)
    time.sleep(0.5)


def picture(folder, name):
    if folder:
        data = subprocess.run(ADB + ["exec-out", SHOT + " /dev/dri/card0"], check=True, capture_output=True).stdout
        (Path(folder) / (name + ".ppm")).write_bytes(data)


def main(snapshot, pictures=None):
    subprocess.run(ADB + ["push", snapshot, SHOT], check=True, capture_output=True)
    shell("chmod 0700 " + SHOT)
    found = state()[2]
    print("found: setting %d" % found)
    try:
        open_display()
        picture(pictures, "start")
        press(*[LEFT] * 9)
        expect("lowest step is lit", state(), (1, 0, 31))
        picture(pictures, "lowest")
        for step in range(2, 9):
            press(RIGHT)
            expect("step %d" % step, state(), (step, 0, step * 255 // 8))
            if step == 4:
                picture(pictures, "middle")
        press(RIGHT)
        expect("Right at the highest stays", state(), (8, 0, 255))
        picture(pictures, "highest")
        press(LEFT, LEFT, LEFT, LEFT, LEFT)
        expect("back to step 3", state(), (3, 0, 95))
        press(END)                                          # Home, then left alone until the screen timeout
        timeout = int(shell("cat /etc/flip/screen_timeout 2>/dev/null || echo 60"))
        if not 0 < timeout <= 300:
            sys.exit("the screen timeout is Never: the dark screen cannot be tried")
        time.sleep(timeout + 3)
        expect("dark after the timeout: panel light off", state()[1] != 0, True)
        press(DOWN)
        time.sleep(1)
        expect("woken at the chosen step", state(), (3, 0, 95))
        shell("systemctl reset-failed flip-ui; systemctl restart flip-ui")   # its start limit is five in two minutes
        time.sleep(4)
        expect("kept over a restart of the interface", state(), (3, 0, 95))
    finally:
        open_display()
        want = min(8, max(1, (found * 8 + 127) // 255))
        press(*[LEFT] * 9)
        press(*[RIGHT] * (want - 1))
        print("put back: level, light, setting = %s" % (state(),))
        press(END)
        shell("rm -f " + SHOT)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    main(*sys.argv[1:])
