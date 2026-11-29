"""Suspend on the phone, and the Clock timer waking it, silently (phone.silent(): the timer makes no sound and does
not vibrate). A one-minute timer is started from the Timer tab; /etc/flip/autosuspend is set (this development phone
has /state/devmode, where flip-suspendd suspends only when asked; a phone as shipped suspends by default) and the lid
is closed. The phone's USB data link is then taken down by a script on the phone (the MediaTek USB driver holds a
wake lock while a host is attached, as stock's does: a phone on a computer never suspends; a person would unplug it)
and brought back after 100 s of awake time. The phone goes dark, flip-suspendd suspends it, and the timer's wake-up
timer on CLOCK_BOOTTIME_ALARM wakes it at its end: it rings (Time's up) with its wake lock, so it stays up for the host.
Checked: the kernel's suspend count grew (it really suspended), the same boot (no restart), the timer ran out while
asleep (its store says EXPIRED) and the ring page is up; then Stop, the lid opened. Afterwards the switch is gone and
the timer and stopwatch stores are as they were. Not covered here: an incoming call or text waking it (a far-end
test), a key, and a night unplugged (a person: docs/platform/wakeups.md)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MENU_CLOCK = j.digit("9")
SWITCH = "/etc/flip/autosuspend"
GADGET = "/sys/kernel/config/usb_gadget/g1/UDC"
RESULT = "/run/flip-suspend-test"


def suspends(phone):
    return int(phone.ssh("cat /sys/power/suspend_stats/success").strip() or 0)


def timer_phase(phone):
    fields = phone.ssh("cat /etc/flip/timer 2>/dev/null; true").split()
    return fields[2] if len(fields) > 2 else ""


def body(phone):
    if phone.ssh(f"[ -e {SWITCH} ] && echo set; true").strip():
        raise j.JourneyError(f"{SWITCH} is set already: this journey starts without it")
    before, slept = phone.boot_id(), suspends(phone)
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_CLOCK}:600,{j.OK}:2500,{j.LEFT}:600,{j.LEFT}:600,{j.RIGHT}:1500")
    phone.keys(f"{j.digit('1')}:300,{j.digit('0')}:300,{j.digit('0')}:300")
    phone.expect("Start", "Erase")                     # 00h 01m 00s (the digits are large for OCR; the store proves it)
    phone.keys(f"{j.OK}:1500")
    if timer_phase(phone) != "1":
        raise j.JourneyError(f"the timer did not start: phase {timer_phase(phone)!r}")
    started = time.monotonic()
    phone.steps.append("a one-minute timer started from the Timer tab")
    phone.ssh(f"touch {SWITCH}")
    phone.lid(True, 0.5)
    phone.ssh(f"mkdir -p -m 700 {RESULT}; rm -f {RESULT}/after; nohup sh -c 'echo > {GADGET}; sleep 100; "
              f"echo musb-hdrc > {GADGET}; cat /sys/power/suspend_stats/success > {RESULT}/after' "
              ">/dev/null 2>&1 </dev/null &")
    phone.steps.append("suspend asked for (development phone), the lid closed, USB taken down by the phone")
    deadline = started + 330                          # 100 s awake, the time asleep, the link coming back
    after = ""
    while time.monotonic() < deadline:
        time.sleep(5)
        if phone.boot_id() is not None:
            after = phone.ssh(f"cat {RESULT}/after 2>/dev/null; true").strip()
            if after:
                break
    now = phone.boot_id()
    if now is None:
        raise j.JourneyError("the phone did not come back within 330 s (suspended and not woken, or USB not back)")
    if now != before:
        raise j.JourneyError("the phone restarted instead of waking from suspend")
    grew = int(after or suspends(phone)) - slept
    if grew < 1:
        raise j.JourneyError("the kernel's suspend count did not grow: it never suspended with USB down")
    phone.steps.append(f"it suspended ({grew} time(s)) and woke, same boot; USB back")
    if timer_phase(phone) != "3":
        raise j.JourneyError(f"the timer is not run out after the wake-up: phase {timer_phase(phone)!r}")
    phone.lid(False, 2)
    phone.expect("Time's up", "Stop", timeout=10)
    phone.publish("timer-woke", "Woken from suspend by the timer: Time's up")
    phone.steps.append("the timer's end woke it: Time's up on the screen")
    phone.keys(f"{j.OK}:1500")
    if timer_phase(phone) != "0":
        raise j.JourneyError("Stop did not stop the timer")


def run(phone):
    held = {name: phone.setting(name) for name in ("timer", "stopwatch")}
    try:
        with phone.silent():
            body(phone)
    finally:
        phone.ssh(f"rm -f {SWITCH}; rm -rf {RESULT}; true")
        phone.lid(False, 1)
        phone.home()
        for name, was in held.items():
            phone.setting_put(name, was)
            if phone.setting(name) != was:
                raise j.JourneyError(f"NOT PUT BACK on the phone: the {name} store")
    if phone.ssh(f"[ -e {SWITCH} ] && echo set; true").strip():
        raise j.JourneyError(f"NOT PUT BACK on the phone: {SWITCH} is still set")
    phone.steps.append("the suspend switch removed; the timer and stopwatch stores as they were")
