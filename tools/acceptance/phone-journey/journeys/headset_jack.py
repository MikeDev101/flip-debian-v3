"""The wired headset on the phone, silently: plugs and unplugs are the ACCDET driver's own switch reports
(SW_MICROPHONE_INSERT for a 4-pole headset, SW_HEADPHONE_INSERT for 3-pole headphones) written into its input device,
so the audio daemon and the GUI read exactly what a real plug makes them read; the sound is a WAV of silence.
Checked: the daemon's jack state; the codec's own route while media plays (the headphone amplifiers on and the
loudspeaker's off with a plug in, the other way round without); an unplug pauses media at once (never the
loudspeaker); the status bar shows the stock headset icon while one is in and not after. Not covered here (a person
with a real headset): the sound in the headset itself, its microphone, its button."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

SW_HEADPHONE_INSERT, SW_MICROPHONE_INSERT = 2, 4
HEADSET, HEADPHONE = 4, 8                       # flip-jack.h: the stock output devices
SILENCE = "/run/flip-jack-test/silence.wav"
STATUS_BAR = (0, 0, 240, 22)


def jack(phone, code, value):
    """One switch report into the ACCDET input device (an unplug clears the switch the plug set)."""
    phone.ssh("python3 -c 'import struct; open(\"/dev/input/event0\", \"wb\", buffering=0).write(struct.pack(\"<IIHHi\", "
              f"0, 0, 5, {code}, {value}) + struct.pack(\"<IIHHi\", 0, 0, 0, 0, 0))'")
    time.sleep(1.5)


def status(phone):
    line = phone.ssh("flip-audio-native status").splitlines()[0]
    return dict(field.split("=") for field in line.split())


def route(phone):
    """Which amplifiers the codec has on: 'headset', 'speaker' or what it is."""
    text = phone.ssh("amixer -c 0 cget name=Audio_Amp_L_Switch; amixer -c 0 cget name=Speaker_Amp_Switch")
    values = [line.split("=")[1] for line in text.splitlines() if ": values=" in line]
    return {("1", "0"): "headset", ("0", "1"): "speaker"}.get(tuple(values), "+".join(values))


def play(phone):
    """Start the silent WAV and wait until the codec has a route up (playback opened), up to 8 s: a fixed 2.5 s
    was sometimes short after an unplug's pause and stop (2026-11-23, 0+0 read once in a full run)."""
    phone.ssh(f"nohup flip-audio-native playat 0 {SILENCE} >/dev/null 2>&1 </dev/null &")
    deadline = time.monotonic() + 8
    time.sleep(1)
    while route(phone) == "0+0" and time.monotonic() < deadline:
        time.sleep(0.5)


def stop(phone):
    phone.ssh("flip-audio-native stop >/dev/null 2>&1; true")


def bar(phone):
    return phone.screen().convert("RGB").crop(STATUS_BAR)


def differs(a, b):
    return sum(1 for p, q in zip(a.getdata(), b.getdata()) if sum(abs(x - y) for x, y in zip(p, q)) > 60)


def run(phone):
    if phone.ssh("[ -e /run/flip-quiet-test ] && echo quiet; true").strip():
        raise j.JourneyError("the audio service is in its quiet test mode (/run/flip-quiet-test, left by a test): media "
                             "plays on the earpiece by design until the next boot, so the loudspeaker route cannot be read")
    if status(phone).get("jack") != "0":
        raise j.JourneyError("a headset is in already: this journey starts without one")
    phone.ssh("mkdir -p -m 700 /run/flip-jack-test && python3 -c 'import wave; w = wave.open(\"" + SILENCE +
              "\", \"wb\"); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(bytes(48000 * 4 * 30)); w.close()'")
    try:
        phone.home()
        time.sleep(2)
        before = bar(phone)

        jack(phone, SW_MICROPHONE_INSERT, 1)
        if status(phone)["jack"] != str(HEADSET):
            raise j.JourneyError(f"plugged (4-pole): the audio daemon's jack is {status(phone)['jack']}, not {HEADSET}")
        plugged = bar(phone)
        if differs(before, plugged) < 20:
            raise j.JourneyError("plugged: the status bar shows no headset icon")
        phone.steps.append("4-pole plug: the daemon's jack is the headset; the status bar shows the headset icon")
        play(phone)
        if route(phone) != "headset":
            raise j.JourneyError(f"media with the headset in plays on: {route(phone)}")
        phone.steps.append("media plays on the headset: headphone amplifiers on, the loudspeaker's off")

        jack(phone, SW_MICROPHONE_INSERT, 0)
        now = status(phone)
        if now["jack"] != "0" or now["paused"] != "1":
            raise j.JourneyError(f"unplugged while playing: jack {now['jack']}, paused {now['paused']} (must pause)")
        phone.steps.append("unplugged while playing: media paused at once")
        stop(phone)
        if differs(before, bar(phone)) > 40:
            raise j.JourneyError("unplugged: the status bar still differs from before (the icon stayed)")
        phone.steps.append("the headset icon is gone")
        play(phone)
        if route(phone) != "speaker":
            raise j.JourneyError(f"media without a headset plays on: {route(phone)}")
        stop(phone)
        phone.steps.append("without a headset media plays on the loudspeaker again")

        jack(phone, SW_HEADPHONE_INSERT, 1)
        if status(phone)["jack"] != str(HEADPHONE):
            raise j.JourneyError(f"plugged (3-pole): the jack is {status(phone)['jack']}, not {HEADPHONE}")
        play(phone)
        if route(phone) != "headset":
            raise j.JourneyError(f"media with headphones in plays on: {route(phone)}")
        jack(phone, SW_HEADPHONE_INSERT, 0)
        if status(phone)["paused"] != "1":
            raise j.JourneyError("headphones unplugged while playing: media did not pause")
        phone.steps.append("3-pole headphones: the same (headphones' route, unplug pauses)")
    finally:
        stop(phone)
        for code in (SW_MICROPHONE_INSERT, SW_HEADPHONE_INSERT):     # never left plugged in
            phone.ssh("python3 -c 'import struct; open(\"/dev/input/event0\", \"wb\", buffering=0).write(struct.pack(\"<IIHHi\", "
                      f"0, 0, 5, {code}, 0) + struct.pack(\"<IIHHi\", 0, 0, 0, 0, 0))'; true")
        phone.ssh("rm -rf /run/flip-jack-test")
        phone.home()
    if status(phone)["jack"] != "0":
        raise j.JourneyError("the jack is not back to unplugged")
