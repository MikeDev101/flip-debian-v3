"""AUDIBLE: the Timer's "Time's up" sounds; run only when the phone may sound. The `timer` journey runs
the same Timer silenced (its sound off); this one sets the timer's sound to the first tone for the test (put back
byte for byte with the stores; this phone keeps it off outside a window): a 5-second timer
typed on Clock's Timer tab and started; when it runs out, "Time's up" with Stop and the audio service playing (its own
playback status, as `listen` reads it) although the ringer mode is Silent (stock: the timer is not the ringer); Stop
ends the page's ringing and the sound, the timer back to its five seconds. The timer and stopwatch stores and the
timer's sound are put back byte for byte."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import timer


def body(phone):
    timer.timer_tab(phone)
    phone.keys(f"{j.digit('5')}:400")
    phone.expect("05s", "Start")
    with phone.listening(20) as heard:
        phone.keys(f"{j.OK}:300")                                  # Start
        timer.phase(phone, "timer", 1, "Start")
        phone.expect("Time's up", "Stop", timeout=12)
        time.sleep(2)
    if heard.get("problem"):
        raise j.JourneyError(f"the sound could not be watched: {heard['problem']}")
    if not heard.get("sounded"):
        raise j.JourneyError("Time's up showed but the audio service played nothing")
    phone.steps.append("five seconds ran out: Time's up, the sound playing (ringer mode Silent)")
    phone.keys(f"{j.OK}:1500")                                     # Stop
    timer.phase(phone, "timer", 0, "Stop")
    time.sleep(1)
    if " generation=0 " not in phone.ssh("flip-audio-native status 2>/dev/null; true"):
        raise j.JourneyError("Stop left the timer's sound playing")
    phone.expect("05s", "Start")
    phone.steps.append("Stop ended the sound; the timer back to its five seconds")


def run(phone):
    held = {name: phone.setting(name) for name in ("timer", "stopwatch", "timer_sound")}
    try:
        # this phone keeps the timer silent (outside an audible run): the default tone for the test
        sound = held["timer_sound"]
        phone.setting_put("timer_sound", (sound[0] if sound else "600", b"1\n"))
        body(phone)
    finally:
        phone.home()
        for name, was in held.items():
            phone.setting_put(name, was)
            if phone.setting(name) != was:
                raise j.JourneyError(f"NOT PUT BACK on the phone: the {name} store")
    phone.steps.append("the timer and stopwatch stores and the timer sound are back as they were, byte for byte")
