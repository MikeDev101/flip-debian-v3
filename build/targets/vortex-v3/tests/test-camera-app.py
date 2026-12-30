#!/usr/bin/env python3
"""The Camera app on the Vortex V3, end to end on the phone, as a user drives it (keys on the keypad's own input).

Usage: test-camera-app.py DRM_SNAPSHOT EVIDENCE_DIRECTORY

DRM_SNAPSHOT: tests/drm-snapshot.c built for arm64 (static: the phone has no libdrm). Steps: End goes Home, OK
opens the Menu and its 7 the Camera page (the keypad has no camera key); a live preview
appears (two screens a second apart differ); OK takes a photo, which must appear in DCIM/Camera as a JPEG of
1200x1600; Gallery (left softkey) opens it; Back twice returns. Screens go to EVIDENCE_DIRECTORY only: they show
whatever the camera sees, so they are never committed. The photo taken is deleted again at the end.
"""
import os
import struct
import subprocess
import sys
import time

ADB = ["adb", "-s", os.environ.get("VORTEX_ADB_SERIAL", "VORTEXV3-DIAG")]
REMOTE = "/run/vortex-camera-app"
CAMERA_DIR = "/var/lib/flip/media/DCIM/Camera"
# (device, code): the keypad is event1; End (KEY_F24) is on the PMIC keys, event0. Only codes a device declares
# reach the interface, so each key goes to its own device. SOS (F14) is the left softkey, Back the right one.
END, OK, SEVEN, LEFT_SOFT, RIGHT_SOFT = (0, 194), (1, 28), (1, 8), (1, 184), (1, 158)
PRESS = r'''import struct,sys,time
fds={}
def ev(d,t,c,v):fds[d].write(struct.pack("llHHi",0,0,t,c,v))
for key in sys.argv[1:]:
    d,code=map(int,key.split(":"))
    if d not in fds:fds[d]=open("/dev/input/event%d"%d,"wb",buffering=0)
    ev(d,1,code,1);ev(d,0,0,0);time.sleep(0.08);ev(d,1,code,0);ev(d,0,0,0);time.sleep(0.15)
'''


def shell(command, check=True):
    return subprocess.run(ADB + ["shell", command], check=check, capture_output=True, text=True, timeout=60).stdout


def press(*keys):
    shell(f"sudo -n python3 -I {REMOTE}/press.py " + " ".join(f"{d}:{c}" for d, c in keys))


def screen(out, name):
    data = subprocess.run(ADB + ["exec-out", f"sudo -n {REMOTE}/drm-snapshot /dev/dri/card0"], check=True,
                          capture_output=True, timeout=30).stdout
    path = os.path.join(out, name + ".ppm")
    with open(path, "wb") as f:
        f.write(data)
    return data


def photos():
    return set(shell(f"sudo -n ls {CAMERA_DIR} 2>/dev/null", check=False).split())


def main():
    snapshot, out = sys.argv[1:3]
    os.makedirs(out, exist_ok=True)
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(("PASS" if ok else "FAIL") + ": " + name + (" " + detail if detail else ""), flush=True)

    shell(f"sudo -n mkdir -p -m 0755 {REMOTE} && sudo -n chown $(id -u) {REMOTE}")
    subprocess.run(ADB + ["push", snapshot, f"{REMOTE}/drm-snapshot"], check=True, capture_output=True)
    with open(os.path.join(out, "press.py"), "w") as f:
        f.write(PRESS)
    subprocess.run(ADB + ["push", os.path.join(out, "press.py"), f"{REMOTE}/press.py"], check=True, capture_output=True)
    shell(f"chmod 0755 {REMOTE}/drm-snapshot")
    lid = shell("sudo -n python3 -c \"import fcntl,array;b=array.array('B',[0]*8);"
                "fcntl.ioctl(open('/dev/input/event2','rb'),0x8008451b,b);print(b[0]&1)\"", check=False).strip()
    if lid == "1":
        print("FAIL: the lid is closed; the Camera needs the inner screen")
        return 1
    before = photos()
    try:
        press(END)                                      # wakes the screen if it is off
        time.sleep(1)
        press(END)                                      # Home
        time.sleep(1.5)
        press(OK)
        time.sleep(1.5)
        press(SEVEN)
        time.sleep(0.7)
        press(OK)
        time.sleep(5)
        a = screen(out, "1-preview")
        time.sleep(1)
        b = screen(out, "2-preview")
        check("live preview (screens differ)", a != b and len(a) > 1000)
        owner = shell("pgrep -f '^flip-camera-v4l2$' >/dev/null && echo running", check=False).strip()
        check("camera producer running", owner == "running")
        press(OK)
        made = set()
        for _ in range(30):
            time.sleep(0.5)
            made = photos() - before
            if made:
                break
        check("photo saved", len(made) == 1, " ".join(sorted(made)))
        time.sleep(1.5)
        screen(out, "3-after-shot")
        if made:
            name = made.pop()
            data = subprocess.run(ADB + ["exec-out", f"sudo -n cat {CAMERA_DIR}/{name}"], check=True,
                                  capture_output=True, timeout=30).stdout
            with open(os.path.join(out, name), "wb") as f:
                f.write(data)
            size = None
            i = 2
            while i + 9 < len(data) and data[0:2] == b"\xff\xd8":
                marker, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    size = struct.unpack(">HH", data[i + 5:i + 9])[::-1]
                    break
                i += 2 + length
            check("JPEG 1200x1600 (portrait)", size == (1200, 1600), str(size))
            press(LEFT_SOFT)                            # Gallery, on the photo just taken
            time.sleep(3)
            screen(out, "4-gallery")
            press(RIGHT_SOFT)
            time.sleep(2)
            screen(out, "5-back-to-camera")
            press(RIGHT_SOFT)
            left = time.monotonic()
            gone = ""
            while not gone and time.monotonic() - left < 10:
                time.sleep(0.25)
                gone = shell("pgrep -f '^flip-camera-v4l2$' >/dev/null || echo stopped", check=False).strip()
            check("camera released after Back", gone == "stopped", "after %.1f s" % (time.monotonic() - left))
            shell(f"sudo -n rm -f {CAMERA_DIR}/{name}")
        press(END)                                      # leave the phone at Home
    finally:
        shell(f"sudo -n rm -rf {REMOTE}", check=False)
    print("RESULT", "PASS" if all(results) else "FAIL")
    return 0 if all(results) else 1


sys.exit(main())
