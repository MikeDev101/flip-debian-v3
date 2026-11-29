"""Airplane mode survives a restart, and turning it off brings the radio back.

  on       Settings > Network > Airplane mode (the first row) switched on with the keypad: the saved choice is 1 and
           flip-flight reports cellular off;
  restart  the phone restarted (and committed, as the development host must): the radio adapter keeps the saved
           choice before RF ("+FLIPRADIO: airplane mode kept from the saved setting" in this boot's event log), the
           saved choice still 1, cellular off, Wi-Fi off, the radio not registered;
  off      the same row switched off: the saved choice 0, and the radio ready again (registered, IMS, SMS ready, alert
           channels applied, the emergency list as before the test) within 180 s; Wi-Fi and Bluetooth as before.
Whatever happens, the saved choice is put back to off at the end (flip-flight off). The phone restarts once. No call
or text is made."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import subprocess
import time

import journey as j

GUARD = j.load("reconfigure_call_guard")                # ready(): the radio's full readiness (radio-recovery-check)
MENU_SETTINGS = j.load("mobile_data_switch").MENU_SETTINGS


def flight(phone):
    """flip-flight status as a dict, and the saved choice."""
    status = dict(field.split("=", 1) for field in phone.ssh("flip-flight status; true").split() if "=" in field)
    return status, phone.ssh("flip-flight saved; true").strip()


def switch(phone, word):
    """Settings > Network, the Airplane mode row (first, focused on opening), OK; then flip-flight must agree."""
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000,{j.OK}:2000")
    phone.expect("Network", "Airplane mode", "Mobile network")
    phone.expect_focus("Airplane mode")
    phone.keys(f"{j.OK}:3000")
    want = "1" if word == "on" else "0"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status, saved = flight(phone)
        if saved == want and status.get("airplane") == want:
            break
        time.sleep(1)
    else:
        raise j.JourneyError(f"airplane mode {word}: flip-flight reports {status} saved {saved!r}")
    phone.home()
    return status


def run(phone):
    status, saved = flight(phone)
    if saved != "0" or status.get("airplane") != "0" or status.get("cellular") != "on":
        raise j.JourneyError(f"airplane mode is not off with cellular on before the test ({status}, saved {saved!r})")
    if GUARD.busy(phone) != "IDLE":
        raise j.JourneyError("the phone is not idle: nothing was changed")
    before = GUARD.ready_within()
    if not before:
        raise j.JourneyError("the radio is not ready before the test")
    phone.steps.append(f"admitted: airplane off, cellular on, Wi-Fi {status.get('wifi')}, Bluetooth "
                       f"{status.get('bluetooth')}, the radio ready")
    try:
        now = switch(phone, "on")
        if now.get("cellular") != "off":
            raise j.JourneyError(f"airplane mode on: cellular is {now.get('cellular')!r}, not off")
        phone.steps.append("on: switched in Settings; saved 1, cellular off")
        was = phone.boot_id()
        subprocess.run([str(j.FLIP), "reboot"], capture_output=True, timeout=60)
        phone.come_back(was, "after the restart")
        deadline = time.monotonic() + 120                      # the adapter starts and applies the choice before RF
        while time.monotonic() < deadline and "kept from the saved setting" not in phone.ssh(
                "grep -h 'FLIPRADIO: airplane mode' /run/flip-modem.events 2>/dev/null; true"):
            time.sleep(3)
        if "kept from the saved setting" not in phone.ssh("grep -h 'FLIPRADIO: airplane mode' /run/flip-modem.events "
                                                          "2>/dev/null; true"):
            raise j.JourneyError("restart: the radio adapter did not say it kept the saved airplane mode")
        time.sleep(20)                                         # time for a wrong registration to show
        now, saved = flight(phone)
        state = GUARD.RECOVERY.snapshot() or {}
        if saved != "1" or now.get("airplane") != "1" or now.get("cellular") != "off" or now.get("wifi") != "off":
            raise j.JourneyError(f"restart: airplane mode not kept ({now}, saved {saved!r})")
        if state.get("registered") is not False:
            raise j.JourneyError(f"restart: the radio is registered (or unknown: {state.get('registered')!r}) in airplane mode")
        phone.steps.append("restart: the adapter kept the saved choice before RF; saved 1, cellular off, Wi-Fi off, "
                           "the radio not registered 20 s after it said so")
        now = switch(phone, "off")
        started, after = time.monotonic(), None
        while time.monotonic() - started < 180 and not after:
            time.sleep(3)
            after = GUARD.ready(before)
        if not after:
            raise j.JourneyError("off: the radio was not ready again within 180 s")
        now, _ = flight(phone)
        if (now.get("wifi"), now.get("bluetooth")) != (status.get("wifi"), status.get("bluetooth")):
            raise j.JourneyError(f"off: Wi-Fi/Bluetooth are {now.get('wifi')}/{now.get('bluetooth')}, not as before")
        phone.steps.append(f"off: saved 0; the radio ready again (registered, IMS, SMS, alerts, emergency list "
                           f"{after['ecc_count']}) in {time.monotonic() - started:.0f} s; Wi-Fi and Bluetooth as before")
    finally:
        if flight(phone)[1] != "0":
            phone.ssh("flip-flight off; true", timeout=120)
            phone.steps.append("airplane mode put back to off (flip-flight off)")
    phone.home()
