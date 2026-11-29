"""A radio reconfigure is refused while a call is up, and works once the call is gone (the active-call guard).

The operator-pack flow and the degraded-radio repair ask the native init owner to reconfigure the radio
(`ctl.reconfigure vendor.ril-daemon-mtk`: the RIL stopped and brought back through the stock modem reset and ready
path). That must never cut a call: android-init-services.h refuses it (0x0040, `android-shim --service` exit 3)
unless the radio's own call snapshot says exactly idle. The far end calls the silenced phone and lets it ring:
  ringing  the same request is refused, and 10 s later the RIL is the same process (nothing was restarted);
  idle     after the far end hangs up, the same request is accepted (the positive control: the refusal was the
           guard, not a wrong request), and the radio comes back ready (a new RIL; registered, IMS, SMS ready, alert
           channels applied, the emergency list as before) with no phone reboot;
  tidy     the missed call is deleted through Call history's Select, the log as before.
Needs tools/telephony/far-end. The phone is silent for the test. Restarts the radio once (not the phone)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import importlib.util
import threading
import time

import journey as j

POWER_CUT = j.load("sms_power_cut")                     # the radio's call-idle rule (CALLS)
SERVICE = "vendor.ril-daemon-mtk"
REFUSED_BUSY = 3                                        # android-shim --service: the owner answered 0x0040
_spec = importlib.util.spec_from_file_location("radio_recovery", j.TOOLS / "radio-recovery-check.py")
RECOVERY = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(RECOVERY)


def busy(phone):
    return POWER_CUT.call_state(phone)


def ready(before=None):
    state = RECOVERY.snapshot()
    return state if state and not RECOVERY.readiness_errors(state, before) and state["restore_done"] else None


def ready_within(seconds=180):
    """The radio's ready state, waited for: a journey may start right after one that restarted the phone, and
    registration with IMS takes about 50 s after a boot (2026-11-28: one look failed 2 s after poweroff_unreachable)."""
    deadline = time.monotonic() + seconds
    while True:
        state = ready()
        if state or time.monotonic() > deadline:
            return state
        time.sleep(5)


def reconfigure(phone):
    return int(phone.ssh(f"android-shim --service reconfigure {SERVICE}; echo $?").split()[-1])


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if busy(phone) != "IDLE":
        raise j.JourneyError("the phone is not idle: nothing was started")
    before = ready_within()
    if not before:
        raise j.JourneyError("the radio is not ready before the test (registered, IMS, SMS, alerts, emergency list)")
    log = phone.call_log()
    phone.steps.append("admitted: idle, the radio ready")
    with phone.silent():
        caller = threading.Thread(target=lambda: j.far_end("call", "--ring", "40", "--hold", "40", must=False))
        caller.start()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and busy(phone) != "a call is listed":
            time.sleep(1)
        if busy(phone) != "a call is listed":
            caller.join()
            raise j.JourneyError("the far end's call was not listed by the radio within 60 s")
        phone.steps.append("the far end's call is listed by the radio (ringing, silenced)")
        answer = reconfigure(phone)
        time.sleep(10)
        during = RECOVERY.snapshot() or {}
        caller.join()
        if answer != REFUSED_BUSY:
            raise j.JourneyError(f"a reconfigure during the call was not refused as busy (exit {answer})")
        if during.get("radio") != before["radio"]:
            raise j.JourneyError("the RIL was restarted although the reconfigure was refused")
        phone.steps.append("during the call: the reconfigure was refused (busy) and the RIL is the same process 10 s later")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and busy(phone) != "IDLE":
            time.sleep(2)
        if busy(phone) != "IDLE":
            raise j.JourneyError("the call did not end within 60 s of the far end's hang-up")
        answer = reconfigure(phone)
        if answer != 0:
            raise j.JourneyError(f"the reconfigure was refused with no call up (exit {answer})")
        started, after = time.monotonic(), None
        while time.monotonic() - started < 180 and not after:
            time.sleep(3)
            state = ready(before)
            after = state if state and state["radio"] != before["radio"] else None
        if not after:
            raise j.JourneyError("the radio did not come back ready within 180 s of the accepted reconfigure")
        if after["boot_id"] != before["boot_id"]:
            raise j.JourneyError("the phone rebooted")
        phone.steps.append(f"idle: the reconfigure was accepted; a new RIL ready (registered, IMS, SMS, alerts, emergency "
                           f"list {after['ecc_count']}) in {time.monotonic() - started:.0f} s, no phone reboot")
        deadline = time.monotonic() + 20                               # the missed call reaches the log
        while time.monotonic() < deadline and phone.call_log()[:1] == log[:1]:
            time.sleep(2)
        now = phone.call_log()
        if not now or now[0] in log or now[1:] != log[:len(now) - 1]:
            raise j.JourneyError("the test call is not the one new row of the phone's call log; nothing deleted")
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", "1 call")
        if phone.call_log() != log:
            raise j.JourneyError("after Delete the call log is not what it was before the test call")
        phone.steps.append("the test call is deleted, the log as before")
    phone.home()
