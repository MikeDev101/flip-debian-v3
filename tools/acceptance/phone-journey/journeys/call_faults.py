"""Radio faults during a connected call: for each of the three faults the recovery handles (the RIL
killed, the CMUX multiplexer killed, the modem reset; as tools/radio-recovery-check.py makes them), the far end calls,
the phone answers, and the fault comes while the call is up. The call page must go away, the call audio be released
(the audio daemon's call route back to none), the radio come back by itself (registered, IMS, alert channels, the
emergency list), and the call log hold the one new call. The phone is silent for the test; each new call row is
deleted through Call history, as smart_dial does. Needs tools/telephony/far-end; the far end's number is never typed
or printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import importlib.util
import json
import subprocess
import time

import journey as j

RECOVERY = pathlib.Path(__file__).resolve().parents[3] / "radio-recovery-check.py"
FAULTS = (("the RIL killed", "kill -9 $(pidof mtkfusionrild)"), ("the CMUX killed", "kill -9 $(pidof gsm0710muxd)"),
          ("the modem reset", "/usr/local/sbin/ccci-reset reset"))


def audio_call(phone):
    """The audio daemon's call route (0: none), or None when it does not answer."""
    out = phone.ssh("flip-audio-native status 2>/dev/null; true")
    fields = dict(word.split("=", 1) for word in out.split() if "=" in word)
    return int(fields["call"]) if fields.get("call", "").isdigit() else None


def radio_ready():
    spec = importlib.util.spec_from_file_location("radio_recovery_check", RECOVERY)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    state = module.snapshot()
    return bool(state) and not module.readiness_errors(state), state


def until(predicate, timeout, step=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return False


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    try:
        with phone.silent():
            for name, command in FAULTS:
                fault_during_a_call(phone, name, command)
    finally:
        # Nothing of the recovery check's own test state may stay (2026-11-28: its snapshot set the quiet test mode,
        # and the next journey's Speaker was refused; a snapshot only reads now).
        if phone.ssh("[ -e /run/flip-quiet-test ] && echo left; true").strip():
            raise j.JourneyError("the quiet test mode (/run/flip-quiet-test) was left behind")
    phone.home()


def fault_during_a_call(phone, name, command):
    ready, _ = radio_ready()
    if not ready:
        raise j.JourneyError("the radio is not ready (registered, IMS, alert channels) before the test")
    before = phone.call_log()
    far = subprocess.Popen([sys.executable, str(j.VOICE), "call", "--ring", "40", "--hold", "90"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        phone.expect("Incoming call", "Answer", timeout=45)
        phone.keys(f"{j.OK}:2500")                                    # Answer
        phone.expect("Call", "End", absent=("Answer",), timeout=15)
        if not until(lambda: audio_call(phone), 15):
            raise j.JourneyError("the answered call has no call audio route")
        phone.steps.append("the far end's call answered; the call audio is up")
        time.sleep(5)
        phone.ssh(command)
        killed = time.monotonic()
        phone.steps.append(f"{name} during the connected call")
        # stock ends calls when the RIL connection drops; the supervisor says so at once ("+FLIPRADIO: lost")
        if not until(lambda: not j.shows(j.read(phone.screen()), "End"), 10, 1.0):
            raise j.JourneyError(f"{name}: the call page is still up 10 s later")
        phone.steps.append(f"{name}: the call page went away {time.monotonic() - killed:.0f} s later")
        if not until(lambda: audio_call(phone) == 0, 30):
            raise j.JourneyError(f"{name}: the call audio route was not released")
        phone.steps.append(f"{name}: the call audio released")
        if not until(lambda: radio_ready()[0], 180, 5.0):
            raise j.JourneyError(f"{name}: the radio did not come back within 3 minutes: {radio_ready()[1]}")
        phone.steps.append(f"{name}: the radio came back by itself {time.monotonic() - killed:.0f} s later: "
                           "registered, IMS, alert channels, the emergency list")
    finally:
        if far.poll() is None:
            far.wait(timeout=180)
        phone.home()
    made = [row for row in phone.call_log() if row not in before]
    if len(made) != 1 or phone.call_log()[1:] != before:
        raise j.JourneyError(f"the call log holds {len(made)} new rows, not the one call, over the older ones")
    phone.steps.append(f"{name}: the call log holds the one new call over the older ones")
    phone.call_history_select()
    phone.delete_ticked(1, "Delete calls?", "1 call")
    if phone.call_log() != before:
        raise j.JourneyError("after Delete the call log is not what it was before the test call")
    phone.steps.append(f"{name}: the test call's row is deleted; the call log is as it was")
