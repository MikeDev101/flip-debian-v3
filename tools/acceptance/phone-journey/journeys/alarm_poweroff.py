"""AUDIBLE: an alarm rings out loud after the phone was switched off; run only when the phone may sound
("the ring after such a start", not proven on 2026-11-22).

An alarm set through Clock about six minutes ahead (alarm_ring's steps); the phone switched off with the cable in, so
the bootloader starts charging mode; the kernel's power-on alarm (the GUI keeps it at the alarm minus 2 minutes,
STATUS 2026-11-22) restarts it into the normal system, boot mode 0, bootreason rtc; the boot is committed as the
development host must; at its minute the alarm rings (the ringing page, the audio service playing although the
ringer mode is Silent), Stop ends it, and the alarm is deleted (store byte for byte). Not covered: truly off without
the cable (needs a person with the phone)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import journey as j
from journeys import alarm_ring

AHEAD = 6


def run(phone):
    if phone.ssh("cat /sys/class/power_supply/charger/online").strip() != "1":
        raise j.JourneyError("no charger online: this journey needs the USB cable in")
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on the main root")
    before, hour, target = alarm_ring.set_alarm(phone, AHEAD)
    try:
        boot = phone.boot_id()
        phone.ssh("nohup /sbin/poweroff >/dev/null 2>&1 </dev/null &")
        phone.steps.append("switched off with the cable in")
        boot = phone.come_back(boot, "in charging mode")
        mode = phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip()
        if mode not in ("8", "9"):
            raise j.JourneyError(f"after power-off: boot mode {mode!r}, not charging mode")
        phone.steps.append(f"charging mode (boot mode {mode}) until the power-on alarm")
        phone.come_back(boot, "started by the power-on alarm", seconds=AHEAD * 60 + 120)
        mode = phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip()
        reason = phone.ssh("tr ' ' '\\n' < /proc/cmdline | sed -n 's/^androidboot.bootreason=//p'; true").strip()
        if mode != "0" or reason != "rtc":
            raise j.JourneyError(f"the restart was boot mode {mode!r}, bootreason {reason!r}: not the RTC's")
        phone.steps.append("restarted by the RTC into the normal system (boot mode 0, bootreason rtc), committed")
        alarm_ring.rings(phone, hour, target)
    finally:
        if phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip() in ("8", "9"):
            import subprocess
            subprocess.run([str(j.FLIP), "reboot"], capture_output=True, timeout=60)   # never left in charging mode
            phone.come_back(phone.boot_id(), "after leaving charging mode")
        alarm_ring.delete(phone, before)
