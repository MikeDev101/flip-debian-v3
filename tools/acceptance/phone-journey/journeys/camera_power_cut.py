"""An abrupt kernel reset while the camera saves a photo (crash coverage: reset
modes for the camera save). Twice a photo is taken with the phone's camera and the kernel resets the phone (sysrq b)
at a coarse moment of flip-camera-store (a hidden .camera-PID-NONCE.tmp written and synced, renamed to its Photo_
name with no replace, the folder synced):
  temp     the hidden temporary file has appeared
  renamed  a new photo has appeared under its own name
After each restart the camera folder must hold every photo it held before, unchanged (names and sizes), and at most
one new one, a whole JPEG (its first and last bytes FF D8 and FF D9); a hidden temporary file the reset left must be
swept by the next photo taken a minute later (flip_sweep.h). Safety from sms_power_cut: no call (checked
again by the trigger before the reset), a trigger with its own lifetime, killed and confirmed gone. Afterwards every
photo this run made is deleted through Gallery, and the folder is as it was. Nothing is published. Two restarts."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import time

import journey as j
from journeys import sms_power_cut as cut

SHARE = j.load("share_photos")
CAMERA = "/var/lib/flip/media/DCIM/Camera"
MODES = ("temp", "renamed")
TRIGGER = cut.CALLS + r'''import os, sys, time
mode, place, life = sys.argv[1], sys.argv[2], float(sys.argv[3])
folder = "/var/lib/flip/media/DCIM/Camera"
old = set(os.listdir(folder))
open(place + "/ready", "x").close()
def new(hidden):
    return any(n not in old and n.startswith(".camera-") == hidden and (hidden or n.endswith(".jpg"))
               for n in os.listdir(folder))
end = time.monotonic() + life
while time.monotonic() < end:
    if new(mode == "temp"):
        break
    time.sleep(0.0005)
else:
    sys.exit(0)
busy = calls_busy()
if busy:
    with open(place + "/aborted", "x") as marker:
        marker.write(busy + "\n")
    sys.exit(0)
with open("/proc/sysrq-trigger", "w") as trigger:
    trigger.write("b")
'''
SIZES = f"cd {CAMERA} && for f in $(ls -A); do printf '%s %s\\n' \"$f\" \"$(stat -c %s \"$f\")\"; done"


def folder(phone):
    return dict(line.rsplit(" ", 1) for line in phone.ssh(SIZES).splitlines() if " " in line)


def whole_jpeg(phone, name):
    ends = phone.ssh(f"head -c 2 '{CAMERA}/{name}' | od -An -tx1; tail -c 2 '{CAMERA}/{name}' | od -An -tx1").split()
    return ends == ["ff", "d8", "ff", "d9"]


def shoot(phone):
    phone.open_app("Camera", wait=4000)
    phone.expect("Capture", "Gallery", timeout=12)
    phone.keys(f"{j.OK}:100")                                       # the shutter: the save the trigger waits for


def run(phone):
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on its main root")
    cut.ensure_idle(phone)
    start = folder(phone)
    photos = {n: s for n, s in start.items() if not n.startswith(".")}
    run = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    made, reset_at = [], time.monotonic()
    try:
        for mode in MODES:
            before = folder(phone)
            cut.reset_during(phone, f"{cut.WATCHERS}-{run}-camera-{mode}", mode, TRIGGER, lambda: shoot(phone), 120)
            reset_at = time.monotonic()
            after = folder(phone)
            kept = {n: s for n, s in after.items() if n in before}
            if kept != before:
                raise j.JourneyError(f"{mode}: the camera folder's earlier files are not all there unchanged")
            new = [n for n in after if n not in before and not n.startswith(".")]
            hidden = [n for n in after if n not in before and n.startswith(".camera-")]
            if len(new) > 1 or any(not whole_jpeg(phone, n) for n in new):
                raise j.JourneyError(f"{mode}: {len(new)} new photos after the reset, or one not a whole JPEG")
            made += new
            phone.steps.append(f"{mode}: reset during the save; after the restart {'a whole new photo' if new else 'no new photo'}"
                               f", every earlier one unchanged" + (f"; {len(hidden)} hidden temporary file left" if hidden else ""))
        if any(n.startswith(".camera-") for n in folder(phone)):
            time.sleep(max(0, reset_at + 65 - time.monotonic()))
            _, more = phone.take_photos(1)                          # the next photo, a minute on, sweeps them
            made += more
            if any(n.startswith(".camera-") for n in folder(phone)):
                raise j.JourneyError("the next photo did not sweep the hidden temporary files the resets left")
            phone.steps.append("the next photo, a minute on, swept the hidden temporary files the resets left")
    finally:
        SHARE.delete_photos(phone, made)
    left = {n: s for n, s in folder(phone).items() if not n.startswith(".")}
    if left != photos:
        raise j.JourneyError("the camera folder is not what it was before the journey")
    phone.steps.append("the photos this run made deleted through Gallery; the folder as it was")
    phone.home()
