"""Silent and Vibrate on the phone (docs/ui/sound-profile.md), with what follows each mode measured on the phone
itself: the audio service's own "a playback is in progress" and the vibrator's own "running".

First the watch is shown to see both: a tone played through the earpiece at the lowest level (the quiet route of
the sound tests) must be seen as sound, and the short buzz of entering Vibrate as vibration. Then, with the far
end: in Vibrate a text and a call vibrate and make no sound; in Silent, with the volume raised so that only the
mode keeps the phone quiet, a text and a call do neither. The keys, the stored numbers and the Sound page are
checked on the way; mode, volume, the test conversation and the two test calls are put back or removed.
Needs tools/telephony/far-end. The phone buzzes a few times (that is the test); it makes no sound unless the
feature is broken."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import call_audio

VOL_DOWN, VOL_UP = 114, 115
TONE = "/usr/share/flip/ringtones/1.wav"
QUIET = "/run/flip-quiet-test"                     # the audio service plays on the earpiece while this exists
LEFT = "if this stopped below the lowest level: Volume Up until a level shows"


def stored(phone, name):
    return phone.ssh(f"cat /etc/flip/{name} 2>/dev/null; true").strip()


def mode(phone):
    return stored(phone, "ringer_mode") or "2"


def heard(phone, what, seconds, action, sound, vibration):
    """ACTION while the phone is watched for SECONDS; what it did must be exactly (SOUND, VIBRATION)."""
    with phone.listening(seconds) as watch:
        result = action()
    got = (watch["sounded"], watch["vibrated"])
    if got != (sound, vibration):
        said = lambda pair: f"{'sound' if pair[0] else 'no sound'}, {'vibration' if pair[1] else 'no vibration'}"
        raise j.JourneyError(f"{what}: {said(got)}; expected {said((sound, vibration))}")
    phone.steps.append(f"{what}: {'sound' if sound else 'no sound'}, {'vibration' if vibration else 'no vibration'}")
    return result


def leftovers(phone, others, calls_before):
    """Whatever test data a stopped run left (the far end's conversation, the test calls) goes through the UI as in the
    run itself; the run's own deletions leave nothing here. A stopped run left both until 2026-11-25."""
    for row in [row for row in phone.conversations() if row[0] not in others]:
        phone.messages_select(row[5])
        phone.delete_ticked(1, "Delete conversations?", "1 conversation")
    if [row[0] for row in phone.conversations()] != others:
        raise j.JourneyError("the far end's test conversation could not be removed")
    call_audio.remove(phone, calls_before)


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if mode(phone) != "2":
        raise j.JourneyError("the phone is not in Normal; this journey starts from Normal")
    volume = int(stored(phone, "volume") or 70)
    calls_before = phone.call_log()
    others = [row[0] for row in phone.conversations()]
    quiet_was = phone.ssh(f"test -e {QUIET} && echo yes; true").strip()
    made = []
    try:
        # ---- the watch can see a sound: one second of a tone on the earpiece at the lowest level ----
        phone.ssh(f": > {QUIET}")
        phone.volume_put(7)
        heard(phone, "the watch, a tone on the earpiece at level 1", 6,
              lambda: phone.ssh(f"(flip-audio-native preview {TONE} >/dev/null 2>&1 &); sleep 1.5; flip-audio-native stop >/dev/null 2>&1; true"),
              True, False)
        if not quiet_was:
            phone.ssh(f"rm -f {QUIET}")

        # ---- the keys: down to the lowest level, Vibrate (felt: the watch sees a vibration), Silent ----
        phone.home()
        phone.keys(f"{VOL_DOWN}:700")
        phone.expect("Alert sounds", timeout=4)         # the keys' panel; the level is read from the store
        if stored(phone, "volume") != "0":
            raise j.JourneyError("Volume Down did not store the lowest level")
        heard(phone, "Volume Down below the lowest level", 5, lambda: phone.keys(f"{VOL_DOWN}:300"), False, True)
        if mode(phone) != "1":                               # its toast has gone by now; it is read on the way back
            raise j.JourneyError("Volume Down below the lowest level did not store Vibrate (1)")

        # ---- Vibrate: a text and a call vibrate, no sound ----
        text, thread = heard(phone, "a text in Vibrate", 140, lambda: phone.far_end_text("silent"), False, True)
        made.append(heard(phone, "a call in Vibrate", 200, phone.missed_call, False, True))

        phone.home()
        phone.keys(f"{VOL_DOWN}:300")
        phone.expect("Silent", timeout=4)
        if mode(phone) != "0":
            raise j.JourneyError("the screen says Silent, the store does not hold 0")
        phone.publish("silent", "Again: Silent")
        phone.keys(f"{VOL_DOWN}:900")
        if mode(phone) != "0":
            raise j.JourneyError("Volume Down below Silent changed the mode")
        phone.steps.append("the store held 1, then 0; nothing below Silent")

        phone.open_app("Settings")
        phone.expect("Settings", "Open")
        phone.keys(f"{j.DOWN}:250,{j.DOWN}:250,{j.DOWN}:400")
        phone.expect_focus("Sound")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Sound", "vibration", "Volume", "Silent")
        phone.publish("sound-page", "Settings > Sound & vibration in Silent")
        phone.home()

        # ---- Silent with the volume up (as the keys during music leave it): only the mode keeps the phone quiet ----
        phone.volume_put(33)
        text, thread = heard(phone, "a text in Silent, the volume at level 5", 140, lambda: phone.far_end_text("silent"), False, False)
        made.append(heard(phone, "a call in Silent, the volume at level 5", 200, phone.missed_call, False, False))
        phone.volume_put(0)

        # ---- back: Vibrate, then level 1 and Normal ----
        phone.home()
        phone.keys(f"{VOL_UP}:300")
        phone.expect("Vibrate", timeout=4)
        if mode(phone) != "1":
            raise j.JourneyError("the screen says Vibrate, the store does not hold 1")
        phone.publish("vibrate", "Vibrate (and its mark in the status bar)")
        phone.keys(f"{VOL_UP}:300")
        phone.expect("Alert sounds", timeout=4)
        if mode(phone) != "2":
            raise j.JourneyError("back at a level, the store does not hold 2")
        phone.steps.append("Up: Vibrate, then level 1 and Normal")

        # ---- the test data goes: the far-end conversation, the two test calls ----
        phone.messages_select(text)
        phone.delete_ticked(1, "Delete conversations?", "1 conversation")
        if [row[0] for row in phone.conversations()] != [other for other in others if other != thread]:
            raise j.JourneyError("after Delete the conversations are not the others, unchanged")
        if phone.call_log()[:2] != made[::-1]:
            raise j.JourneyError("the two newest calls are not this journey's two")
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", "2 calls")
        if phone.call_log() != calls_before:
            raise j.JourneyError("after Delete the call log is not what it was before the journey")
        phone.steps.append("the test conversation and the two test calls are gone, the rest unchanged")
    except j.JourneyError as problem:
        raise j.JourneyError(f"{problem} ({LEFT})") from None
    finally:
        if not quiet_was:
            phone.ssh(f"rm -f {QUIET}")
        phone.home()
        for _ in range(4):                                   # out of the modes by the keys, as a user leaves them
            if mode(phone) == "2":
                break
            phone.keys(f"{VOL_UP}:500")
        phone.volume_put(volume)
        phone.home()
        leftovers(phone, others, calls_before)
    if mode(phone) != "2" or stored(phone, "volume") != str(volume):
        raise j.JourneyError("the mode or the volume was not put back")
    phone.steps.append("Normal and the volume it had")
