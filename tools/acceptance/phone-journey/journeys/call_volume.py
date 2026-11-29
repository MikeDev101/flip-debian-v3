"""AUDIBLE: an answered call on the earpiece and the loudspeaker; run only when the phone may sound
(ledger 1b and 3b).

The far end calls, the phone answers. On the earpiece: the radio's SAR state (AT+FLIPSARSTATE) is off-hook, on the
earpiece, with the cellular head scenario desired and applied (docs/telephony/F-sar.md); Volume Up shows the keys'
panel named "Call" (stock's STREAM_VOICE_CALL) and moves the stored volume up, Volume Down brings it back. Speaker:
the SAR state leaves the earpiece, its scenario applied without the head bit. After the far end hangs up: not
off-hook, the scenario back where it was before the call. The stored volume is put back exactly; the call's row is
deleted through Call history. The phone is otherwise silent; needs tools/telephony/far-end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import subprocess
import time

import journey as j
from journeys import call_audio

VOL_DOWN, VOL_UP = 114, 115


def sar(phone):
    out = phone.ssh("flip-modem at AT+FLIPSARSTATE 2>/dev/null; true")
    line = next((l for l in out.splitlines() if l.startswith("{")), None)
    if not line:
        raise j.JourneyError("the radio did not report its SAR state")
    return json.loads(line)


def settled(phone, want, what, seconds=10):
    """The SAR state once WANT (a predicate) holds and the cellular scenario is applied as desired."""
    deadline = time.monotonic() + seconds
    while True:
        state = sar(phone)
        if want(state) and state["cell_applied"] == state["cell_desired"] and not state["inflight"]:
            return state
        if time.monotonic() > deadline:
            raise j.JourneyError(f"{what}: SAR state {state}")
        time.sleep(1)


def stored_volume(phone):
    held = phone.setting("volume")
    return held[1].decode().strip() if held else None


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    before_log, before_volume = phone.call_log(), phone.setting("volume")
    idle = sar(phone)
    with phone.silent():
        try:
            check(phone, idle)
        finally:
            if before_volume:
                phone.setting_put("volume", before_volume)
            call_audio.remove(phone, before_log)
    if phone.setting("volume") != before_volume:
        raise j.JourneyError("the stored volume is not what it was before the journey")
    phone.steps.append("the stored volume is what it was")
    phone.home()


def check(phone, idle):
    far = subprocess.Popen([sys.executable, str(j.VOICE), "call", "--ring", "40", "--hold", "45"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        phone.expect("Incoming call", "Answer", timeout=45)
        phone.keys(f"{j.OK}:3000")                                     # Answer
        phone.expect("Call", "End", "Speaker", absent=("Answer",), timeout=15)
        ear = settled(phone, lambda s: s["offhook"] and s["earpiece"], "on the earpiece")
        if ear["cell_desired"] == idle["cell_desired"]:
            raise j.JourneyError(f"on the earpiece the cellular SAR scenario did not change from idle ({idle['cell_desired']})")
        phone.steps.append(f"earpiece: off-hook, head scenario {ear['cell_desired']} applied (idle {idle['cell_desired']})")

        start = stored_volume(phone)
        phone.keys(f"{VOL_UP}:700")
        phone.expect("Call", timeout=4)                                # the keys' panel, named for the call stream
        phone.publish("panel", "Volume Up in a call: the Call panel")
        up = stored_volume(phone)
        phone.keys(f"{VOL_DOWN}:900")
        down = stored_volume(phone)
        if start is not None and (up is None or int(up) <= int(start) or down is None or int(down) >= int(up)):
            raise j.JourneyError(f"the call volume did not follow the keys: {start} -> {up} -> {down}")
        phone.steps.append(f"Volume Up/Down in the call: the Call panel, stored volume {start} -> {up} -> {down}")

        phone.keys(f"{j.OK}:2000")                                     # Speaker
        phone.expect("Call", "End", "Earpiece", timeout=8)
        loud = settled(phone, lambda s: s["offhook"] and not s["earpiece"], "on the loudspeaker")
        if loud["cell_desired"] == ear["cell_desired"]:
            raise j.JourneyError("on the loudspeaker the head SAR scenario stayed applied")
        phone.steps.append(f"loudspeaker: head scenario released ({loud['cell_desired']} applied)")
        out, _ = far.communicate(timeout=120)
    finally:
        if far.poll() is None:
            far.kill()
    after = settled(phone, lambda s: not s["offhook"], "after the call", seconds=30)
    if after["cell_desired"] != idle["cell_desired"]:
        raise j.JourneyError(f"after the call the SAR scenario is {after['cell_desired']}, not the idle {idle['cell_desired']}")
    if after["cell_errors"] != idle["cell_errors"]:
        raise j.JourneyError("the radio counted SAR command errors during the call")
    phone.steps.append("after the call: not off-hook, the idle scenario applied, no SAR errors")
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise j.JourneyError("the far end gave no report")
    if result.get("result") != "connected":
        raise j.JourneyError("the far end's call was not connected")
