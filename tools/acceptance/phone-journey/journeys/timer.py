"""Clock's Timer and Stopwatch on the phone, silently (phone.silent(): the timer's sound and vibration off too): the
Timer tab, a 5-second timer typed and erased and typed again, started, paused, resumed, run out to Time's up and
stopped (the store back to what was set); a second one stopped by closing the flip; the Stopwatch started, two laps,
paused and reset; the tabs both ways. The timer and stopwatch stores are put back byte for byte afterwards (the
running interface keeps five seconds as the timer's last length until it next starts: its files are what is put back).
Not covered here: the timer's sound (the phone stays silent) and its wake from suspend (this
development phone does not suspend; the suspend test in docs/platform/wakeups.md)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MENU_CLOCK = j.digit("9")


def stored(phone, name):
    """The fields of a Clock store: ["timer", "1", PHASE, ...]."""
    return phone.ssh(f"cat /etc/flip/{name} 2>/dev/null; true").split()


def phase(phone, name, want, what):
    deadline = time.monotonic() + 4
    while (fields := stored(phone, name))[2:3] != [str(want)]:
        if time.monotonic() > deadline:
            raise j.JourneyError(f"{what}: the {name} store says {fields[:5]}")
        time.sleep(0.5)


def timer_tab(phone):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_CLOCK}:600,{j.OK}:2500")
    phone.keys(f"{j.LEFT}:600,{j.LEFT}:600,{j.RIGHT}:1500")        # from whichever tab it opened on: Alarm, then Timer
    phone.expect("Timer", "Stopwatch", "Settings")


def body(phone):
    timer_tab(phone)
    phone.keys(f"{j.digit('5')}:400,{j.digit('0')}:400,{j.RIGHT_SOFT}:600")      # 5 0, Erase: 5 again
    phone.expect("05s", "Start", "Erase")
    phone.publish("timer-typed", "Timer: five seconds typed")
    phone.keys(f"{j.OK}:300")                                                   # Start
    phase(phone, "timer", 1, "Start")
    phone.keys(f"{j.OK}:600")                                                   # Pause
    phase(phone, "timer", 2, "Pause")
    phone.expect("Paused", "Resume", "Reset")
    phone.publish("timer-paused", "Timer: paused")
    phone.keys(f"{j.OK}:300")                                                   # Resume
    phase(phone, "timer", 1, "Resume")
    phone.expect("Time's up", "Stop", timeout=12)
    phone.publish("timer-up", "Timer: Time's up")
    phone.steps.append("five seconds typed, started, paused, resumed, ran out: Time's up")
    phone.keys(f"{j.OK}:1500")                                                  # Stop
    phase(phone, "timer", 0, "Stop")
    if stored(phone, "timer")[3:5] != ["5000", "5000"]:
        raise j.JourneyError(f"after Stop the timer is not back to its five seconds: {stored(phone, 'timer')[:5]}")
    phone.expect("05s", "Start")
    phone.steps.append("Stop: the timer is back to its five seconds, in the store too")

    phone.keys(f"{j.OK}:300")                                                   # again, and the flip closed on it
    phase(phone, "timer", 1, "Start again")
    deadline = time.monotonic() + 10
    while stored(phone, "timer")[2:3] != ["3"]:                                 # EXPIRED: it rings
        if time.monotonic() > deadline:
            raise j.JourneyError("the second timer did not run out")
        time.sleep(0.5)
    phone.lid(True); phone.lid(False)
    phase(phone, "timer", 0, "closing the flip on Time's up")
    phone.steps.append("closing the flip stops a ringing timer, as it stops an alarm")

    timer_tab(phone)
    phone.keys(f"{j.RIGHT}:1500")
    phone.expect("Stopwatch", "00:00.0", "Start")
    phone.keys(f"{j.OK}:2000,{j.LEFT_SOFT}:800,{j.LEFT_SOFT}:800,{j.OK}:800")   # Start, Lap, Lap, Pause
    phase(phone, "stopwatch", 2, "Pause")
    fields = stored(phone, "stopwatch")
    laps = [int(x) for x in fields[8].split(",")] if len(fields) > 8 and fields[8] != "-" else []
    if len(laps) != 2 or not 0 < laps[0] <= laps[1] <= int(fields[3]):
        raise j.JourneyError(f"two laps, in order, within the total: {fields}")
    phone.expect("Lap 1", "Lap 2", "Resume", "Reset")
    phone.publish("stopwatch-laps", "Stopwatch: two laps, paused")
    phone.keys(f"{j.LEFT_SOFT}:800")                                            # Reset
    phase(phone, "stopwatch", 0, "Reset")
    phone.expect("00:00.0", "Start")
    phone.steps.append("the stopwatch: started, two laps in order, paused, reset (the store too)")
    phone.keys(f"{j.LEFT}:900,{j.LEFT}:1200")
    phone.expect("Alarm", "Timer", "Stopwatch")
    phone.steps.append("Left and Right move between Alarm, Timer and Stopwatch")


def run(phone):
    held = {name: phone.setting(name) for name in ("timer", "stopwatch")}
    try:
        with phone.silent():
            body(phone)
    finally:
        phone.home()
        for name, was in held.items():
            phone.setting_put(name, was)
            if phone.setting(name) != was:
                raise j.JourneyError(f"NOT PUT BACK on the phone: the {name} store")
    phone.steps.append("the timer and stopwatch stores are back as they were, byte for byte")
