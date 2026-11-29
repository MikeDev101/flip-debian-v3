"""An abrupt kernel reset while a setting is saved (crash coverage: reset modes
for settings writes). Twice Settings > Notifications > Message previews is switched (the interface writes
/etc/flip/message_preview with the shared atomic writer: a staging file .message_preview.flipw, synced, renamed over
it) and the phone is reset by the kernel (sysrq b) at a coarse moment:
  staging  the staging file has appeared
  renamed  the setting's file has been replaced or made (its inode changed, or it appeared)
After each restart the setting must read as either its value before or the switched one (a whole 0 or 1, never a
damaged file), every other file of /etc/flip must be as it was (names and bytes), and no staging file may be left
(the interface removes one as it starts: flip_write_sweep). The setting is then put back exactly as it was before
the test (its bytes, or its absence) with the journeys' settings writer. Safety from sms_power_cut: no call (checked
again by the trigger before the reset), a trigger with its own lifetime, killed and confirmed gone. Silent; two
restarts."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import time

import journey as j
from journeys import sms_power_cut as cut

NAME = "message_preview"
MODES = ("staging", "renamed")
TRIGGER = cut.CALLS + r'''import os, sys, time
mode, place, life = sys.argv[1], sys.argv[2], float(sys.argv[3])
target, staging = "/etc/flip/message_preview", "/etc/flip/.message_preview.flipw"
def inode(path=target):
    try:
        return os.stat(path).st_ino
    except OSError:
        return None
first, leftover = inode(), inode(staging)      # an earlier cut's staging file is not this write's moment
open(place + "/ready", "x").close()
end = time.monotonic() + life
while time.monotonic() < end:
    if mode == "staging" and inode(staging) not in (None, leftover):
        break
    if mode == "renamed" and inode() != first:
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
OTHERS = ("cd /etc/flip && for f in $(ls -A | grep -v '^message_preview$' | grep -v '^[.]message_preview[.]flipw$'); do "
          "[ -f \"$f\" ] && printf '%s %s\\n' \"$f\" \"$(sha256sum < \"$f\" | cut -c1-16)\"; done")


def value(phone):
    """The setting as the interface reads it: '1' when absent (its default), else the file's text."""
    return phone.ssh(f"cat /etc/flip/{NAME} 2>/dev/null || echo 1").strip()


def switch(phone):
    """Settings > Notifications > Message previews, OK: the interface writes the switched value."""
    phone.open_app("Settings")
    phone.expect("Settings", "Notifications")
    phone.focus_option("Notifications", limit=12)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Notifications", "Emergency alerts", "Message previews")
    phone.keys(f"{j.DOWN}:600,{j.OK}:100")                         # its second row (settings.c NOTIFY; OCR misreads
                                                                     # the highlighted one); the value read after says


def run(phone):
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on its main root")
    cut.ensure_idle(phone)
    held = phone.setting(NAME)                                     # exact: mode, bytes, owner, or absent
    others = phone.ssh(OTHERS)
    run = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    try:
        for mode in MODES:
            old = value(phone)
            new = "0" if old != "0" else "1"
            cut.reset_during(phone, f"{cut.WATCHERS}-{run}-settings-{mode}", mode, TRIGGER, lambda: switch(phone), 120)
            now = value(phone)
            if now not in (old, new):
                raise j.JourneyError(f"{mode}: after the reset the setting reads neither its old nor its new value")
            if phone.ssh(OTHERS) != others:
                raise j.JourneyError(f"{mode}: other settings files changed across the reset")
            # The interface removes an interrupted write's staging file as it starts (flip_write_sweep)
            deadline = time.monotonic() + 60
            while phone.ssh("ls -A /etc/flip | grep -c '^[.].*[.]flipw$'; true").strip() != "0":
                if time.monotonic() > deadline:
                    raise j.JourneyError(f"{mode}: a staging file is still in /etc/flip a minute after the restart")
                time.sleep(3)
            phone.steps.append(f"{mode}: reset during the save; the setting reads its {'new' if now == new else 'old'} "
                               f"value, whole; every other settings file unchanged; no staging file left")
    finally:
        phone.setting_put(NAME, held)                              # as before the test, bytes or absence
        phone.home()
    if phone.setting(NAME) != held:
        raise j.JourneyError("the setting could not be put back exactly as it was")
    phone.steps.append("the setting put back exactly as it was before the test")
