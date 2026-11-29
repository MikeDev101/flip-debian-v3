"""AUDIBLE: an alarm rings out loud; run only when the phone may sound.

An alarm set through Clock two to three minutes ahead, labelled "Test test test" (the label editor takes 20
characters, as stock's: a label long enough to wrap cannot be typed, only carried in an older store, a host-tested
case: tests/test_clock_face_wrap.py), rings on the phone at its minute: the ringing page shows the time and the label
with Stop, Snooze and Silence; the audio service plays (its own "a playback is in progress", as `listen` reads it) although the ringer
mode is Silent (stock: an alarm is not the ringer); Stop ends the sound and the page. The alarm is then deleted, so
the alarm store is byte for byte as it was. Runs only when the phone has no alarms (every alarm is the person's)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re
import time

import journey as j
from journeys import alarm

LABEL_WORDS = 3                                  # 14 characters: within the label's 20
LABEL_KEYS = f",{j.digit('0')}:300,".join([",".join(f"{j.digit(c)}:300" for c in "8378")] * LABEL_WORDS)   # T9 "test" x3


def phone_clock(phone):
    """(hour, minute, second) on the phone."""
    return tuple(int(x) for x in phone.ssh("date +%H:%M:%S").strip().split(":"))


def set_alarm(phone, ahead):
    """An alarm about AHEAD minutes ahead made through Clock, labelled "Test test test". Returns (the alarm store's
    digest before it, the hour, the minute it rings: the one the editor shows)."""
    before = alarm.store(phone)
    hour, minute, second = phone_clock(phone)
    if minute + ahead + 1 > 59:
        raise j.JourneyError("too close to the hour (the minute column wraps without the hour): run it again in a few minutes")
    phone.keys(f"{j.OK}:1500,{alarm.MENU_CLOCK}:600,{j.OK}:2500")
    phone.expect("Alarm", "No alarms", "New")                      # otherwise it stops: every alarm is the person's
    phone.keys(f"{j.OK}:2000")
    phone.expect("New alarm", "Time", "Repeat", "Save")             # Label is below the fold
    phone.keys(f"{j.OK}:1500")                                     # Time: Set time, the hour column focused
    phone.expect("Set time", "Select")
    phone.keys(f"{j.RIGHT}:400," + ",".join([f"{j.DOWN}:300"] * ahead) + f",{j.OK}:1500")
    phone.expect("New alarm", "Time")
    # The minute it rings is the one the editor shows (it starts at the minute the editor opened, which may already
    # be the next one), not the one computed here.
    shown = re.search(r"time\W+(\d{1,2})\W(\d{2})", j.read(phone.screen()), re.IGNORECASE)   # OCR reads ":" as a space
    if not shown:
        raise j.JourneyError("the alarm's time could not be read on the editor")
    target = int(shown.group(2))
    h, m, s = phone_clock(phone)
    if target <= m or target - m > ahead + 1:
        raise j.JourneyError(f"the editor shows minute {target:02d}, not {ahead} minutes after {m:02d}")
    phone.keys(",".join([f"{j.DOWN}:300"] * 4) + f",{j.OK}:1500")    # Label
    phone.expect("Label", "Save")
    phone.keys(LABEL_KEYS + f",{j.RIGHT}:400,{j.OK}:1500")           # the last word taken, Save
    phone.expect("New alarm", "Test")
    phone.keys(f"{j.LEFT_SOFT}:400")
    phone.expect("Alarm set for", timeout=5, absent=("No alarms",))
    if alarm.store(phone) == before:
        raise j.JourneyError("the alarm is listed but the store did not change")
    phone.steps.append(f"an alarm {target - m} minutes ahead with a {LABEL_WORDS}-word label, in the store")
    return before, hour, target


def rings(phone, hour, target):
    """Wait to eight seconds before the alarm's minute (same hour), then watch it ring on the phone itself: the
    ringing page with its label, the audio service playing; Stop ends page and sound."""
    while True:
        h, m, s = phone_clock(phone)
        remaining = target * 60 - (m * 60 + s)
        if h != hour or remaining <= 8:
            break
        time.sleep(min(remaining - 8, 30))
    with phone.listening(40) as heard:
        phone.expect("Stop", "Snooze", "Test test test", timeout=30)
        phone.publish("ringing", "The alarm ringing: its time and label, Stop, Snooze, Silence")
        time.sleep(3)
    if heard.get("problem"):
        raise j.JourneyError(f"the sound could not be watched: {heard['problem']}")
    if not heard.get("sounded"):
        raise j.JourneyError("the alarm's page rang but the audio service played nothing")
    phone.steps.append("rang at its minute: the ringing page with the label, the sound playing (ringer mode Silent)")
    phone.keys(f"{j.LEFT_SOFT}:1500")                              # Stop
    phone.expect(absent=("Snooze",), timeout=8)
    time.sleep(2)
    if " generation=0 " not in phone.ssh("flip-audio-native status 2>/dev/null; true"):
        raise j.JourneyError("Stop left the alarm sound playing")
    phone.steps.append("Stop ended the ringing page and the sound")


def delete(phone, before):
    """The test alarm deleted through Clock (Options, Delete, confirmed): the store byte for byte as BEFORE."""
    phone.home()
    phone.keys(f"{j.OK}:1500,{alarm.MENU_CLOCK}:600,{j.OK}:2500")
    phone.expect("Alarm", "Options")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Delete")
    phone.focus_option("Delete")                                   # by name: an alarm due soon has more entries
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete this alarm?")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Alarm deleted", "No alarms", timeout=5)
    if alarm.store(phone) != before:
        raise j.JourneyError("the alarm store is not byte for byte what it was before the journey")
    phone.steps.append("deleted: the alarm store is byte for byte what it was")
    phone.home()


def run(phone):
    _, _, second = phone_clock(phone)
    before, hour, target = set_alarm(phone, 2 if second < 30 else 3)
    try:
        rings(phone, hour, target)
    finally:
        delete(phone, before)
