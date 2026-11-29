"""AUDIBLE: plays the far end's tone on the loudspeaker; run only when the phone may sound.
Call audio both ways (through flip-audiod, running as stock's audio HAL user since 2026-11-22): the far end calls,
the phone answers, and digits pressed during the call are heard by the far end, which decodes keypad tones from the
audio it receives (tools/telephony/far-end: "digits", and the received level each second): three on the earpiece,
then the Speaker softkey and three more. The other way: the far end's test tone (its browser's fake microphone, 1 kHz)
comes out of the phone's loudspeaker and the phone's own microphone records it (ALSA): 1 kHz must be the strongest
frequency, more than 60 dB over the median (without a call it is not: 33.8 dB, 167 Hz strongest, 2026-11-22).
The phone is silent for the test; the call's row is deleted through Call history at the end. Needs
tools/telephony/far-end; its number is never printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import subprocess
import time

import journey as j

EARPIECE, SPEAKER = "159", "260"


def press(phone, digits):
    phone.keys(",".join(f"{j.digit(d)}:700" for d in digits))


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    before = phone.call_log()
    with phone.silent():
        try:
            check(phone)
        finally:
            remove(phone, before)
    phone.home()


def check(phone):
    far = subprocess.Popen([sys.executable, str(j.VOICE), "call", "--ring", "40", "--hold", "30"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        phone.expect("Incoming call", "Answer", timeout=45)
        phone.keys(f"{j.OK}:3000")                                     # Answer
        phone.expect("Call", "End", "Speaker", absent=("Answer",), timeout=15)
        time.sleep(2)
        press(phone, EARPIECE)
        phone.steps.append(f"on the earpiece: {EARPIECE} pressed")
        phone.keys(f"{j.OK}:2000")                                     # Speaker
        phone.expect("Call", "End", "Earpiece", timeout=8)
        press(phone, SPEAKER)
        phone.steps.append(f"on the loudspeaker: {SPEAKER} pressed")
        heard_here = downlink(phone)
        out, _ = far.communicate(timeout=120)
    finally:
        if far.poll() is None:
            far.kill()
        phone.home()
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise j.JourneyError("the far end gave no report")
    if result.get("result") != "connected":
        raise j.JourneyError("the far end's call was not connected")
    report = result.get("heard") or {}                             # what Voice heard while connected
    heard = report.get("digits", "")
    levels = [level for level in report.get("level_dbfs_per_second", []) if level is not None]
    phone.steps.append(f"the far end decoded {heard!r} from {report.get('streams', 0)} audio streams it received; "
                       f"loudest second {max(levels, default=None)} dBFS")
    if EARPIECE + SPEAKER not in heard:
        raise j.JourneyError(f"the far end heard {heard!r}, not {EARPIECE + SPEAKER!r} in order")
    if not levels or max(levels) < -50:
        raise j.JourneyError("the far end received no audio above -50 dBFS")
    phone.steps.append("the far end heard every digit, in order, from the earpiece and the loudspeaker routes")
    strongest, ratio = heard_here
    phone.steps.append(f"on the loudspeaker the phone's microphone heard {strongest:.0f} Hz strongest, 1 kHz {ratio:.1f} dB over the median")
    if abs(strongest - 1000) > 15 or ratio < 60:
        raise j.JourneyError("the far end's tone was not heard from the phone's loudspeaker")


def downlink(phone):
    """(strongest Hz, 1 kHz over the median in dB) of 4 s the phone's microphone records from its loudspeaker
    (tools/tone-detect.py measures it)."""
    import importlib.util, tempfile
    spec = importlib.util.spec_from_file_location("tone_detect", pathlib.Path(__file__).resolve().parents[3] / "tone-detect.py")
    tone = importlib.util.module_from_spec(spec); spec.loader.exec_module(tone)
    wav = phone.ssh("arecord -D plughw:0,1 -f S16_LE -r 48000 -c 2 -d 4 /run/flip-call-audio.wav >/dev/null 2>&1; "
                    "cat /run/flip-call-audio.wav; rm -f /run/flip-call-audio.wav", binary=True)
    with tempfile.NamedTemporaryFile(suffix=".wav") as file:
        file.write(wav); file.flush()
        try:
            _, _, strongest, ratio = tone.measure(file.name, 1000)
        except ValueError as error:
            raise j.JourneyError(f"the phone's microphone recorded nothing usable during the call: {error}")
    return strongest, ratio


def remove(phone, before):
    """The test call's row goes through Call history, whatever happened (Call history groups calls of one number:
    the count is the calls this journey made)."""
    phone.home()
    made = [row for row in phone.call_log() if row not in before]
    if made:
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", f"{len(made)} calls" if len(made) > 1 else "1 call")
    if phone.call_log() != before:
        raise j.JourneyError("after Delete the call log is not what it was before the test call")
    phone.steps.append("the test call's row is deleted; the call log is as it was")
