#!/usr/bin/python3 -B
"""Clock journeys: the alarms used every way a person (and the phone) can, on the host, each journey one real run of
the built interface under qemu-arm in the journeys sandbox (tools/ux/journeys/harness.py: synthetic fixtures,
mocked commands, private /etc and /run, no network). Nothing touches the phone.

    python3 -I -B tools/ux/clock-alarm/journeys.py --binary TREE/build/gui/flip-ui [--only NAME ...] [--jobs 6]
                                                  [--theme dark] [--pictures DIR] [--list]

Each journey seeds the alarm store (clock_fixture.py, Wednesday 2026-11-18 06:20 in America/New_York), pins the
alarms' clock with the interface's test hook FLIPUI_ALARM_CLOCK (and moves it, as a network time update would),
optionally writes radio events (a call) or replaces the zone file at given moments, presses keys
(FLIPUI_KEYSCRIPT), and then checks what a person would see (the state dump before each key and at exit), what
was asked of the audio service, the vibrator and the wake lock (FLIPUI_DEVICE_LOG, FLIPUI_JOB_LOG) and what the
store holds afterwards. Exit status: 0 all journeys as required, 1 a failure (printed), 2 could not run.
What this cannot see: sound, the real RTC and suspend, the panel, timing on the phone.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/ux/journeys"))
import harness  # noqa: E402

ZONE = "America/New_York"
TONE1, TONE2 = "/usr/share/flip/ringtones/1.wav", "/usr/share/flip/ringtones/2.wav"
OK, LEFT, RIGHT, BACK, UP, DOWN, END = 28, 139, 48, 158, 103, 108, 116
VOLUP, LID, IDLE = 115, 252, 0
OPEN_CLOCK = "28,10,28:900"                       # Menu, 9 (Clock), Open
INCOMING = '+FLIPCALL: 4,1,1,"+15550100100"'
CONNECTED = '+FLIPCALL: 0,1,1,"+15550100100"'


def at(text, zone=ZONE):
    """Epoch of a local time 'YYYY-MM-DD HH:MM[:SS]'."""
    fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M"
    return int(datetime.strptime(text, fmt).replace(tzinfo=ZoneInfo(zone)).timestamp())


def clock(*steps):
    """FLIPUI_ALARM_CLOCK from (ms, local time) steps."""
    return ",".join("%d:%d" % (ms, at(local)) for ms, local in steps)


class Result:
    def __init__(self, status, states, device, jobs, store, settings, outer):
        self.status, self.states, self.device, self.jobs = status, states, device, jobs
        self.store, self.settings, self.outer = store, settings, outer

    def state(self, index):
        """The screen before key-script item INDEX (0-based), or -1: at exit."""
        dumps = [s for s in self.states if s.get("reason") == "before-key"]
        exits = [s for s in self.states if s.get("reason") == "exit"]
        if index == -1:
            return exits[-1] if exits else {}
        return dumps[index] if index < len(dumps) else {}

    def alarms(self):
        rows = {}
        for line in self.store.splitlines()[1:]:
            f = line.split("\t")
            rows[int(f[0])] = dict(hour=int(f[1]), minute=int(f[2]), days=int(f[3]), enabled=f[4] == "1", vibrate=f[5] == "1",
                                   state=int(f[6]), at=f[7], instant=int(f[8]), missed=f[9], sound=f[10], label=f[11])
        return rows

    def device_lines(self, word):
        return [line.split(" ", 1)[1] for line in self.device if line.split(" ", 1)[1].startswith(word)]


def title(state):
    return state.get("page", {}).get("title", "")


def softkeys(state):
    roles = {item.get("role"): item.get("text", "") for item in state.get("items", []) if item.get("role")}
    return roles.get("soft-left", ""), roles.get("soft-middle", ""), roles.get("soft-right", "")


def texts(state):
    return [item.get("text", "") for item in state.get("items", []) if item.get("kind") == "text"]


def toast(state):
    return next((item.get("text", "") for item in state.get("items", []) if item.get("role") == "toast"), "") if state.get("toast") else ""


SET, SNOOZED, FIRING, IDLE_STATE = 1, 2, 3, 0


class Journey:
    def __init__(self, name, keys, check, store=True, clock_script="", seconds=None, settings=None, events=(),
                 zone_swap=None, store_text=None, missed=False, timer_clock=None):
        self.name, self.keys, self.check, self.store, self.clock = name, keys, check, store, clock_script
        self.timer_clock = timer_clock
        self.seconds, self.settings, self.events, self.zone_swap = seconds, settings or {}, events, zone_swap
        self.store_text, self.missed = store_text, missed


def run(bench, journey, theme, pictures):
    work = bench.base / ("clock-%s-%s" % (journey.name, theme))
    shutil.copytree(bench.fixtures, work, symlinks=True, copy_function=harness.share_or_copy)
    settings = work / "settings"; settings.mkdir()
    if journey.store_text is not None:
        (settings / "alarms").write_text(journey.store_text)
    elif journey.store:
        subprocess.run([sys.executable, "-I", str(HERE / "clock_fixture.py"), str(settings), "2026-11-18 06:20"] +
                       (["--missed"] if journey.missed else []), env=dict(os.environ, TZ=ZONE), check=True, capture_output=True)
    for name, value in journey.settings.items():
        (settings / name).write_text("%s\n" % value)
    zone_dir = work / "zone"; zone_dir.mkdir()
    shutil.copy("/usr/share/zoneinfo/" + ZONE, zone_dir / "localtime")
    seconds = journey.seconds or int(1 + harness.duration_ms(journey.keys) / 1000 + 3)
    values = {"FLIPUI_FAKEFB": work / "fb0", "FLIPUI_FAKEFB1": work / "fb1", "FLIPUI_MOCK": work / "mock", "FLIP_CONTACTS": work / "contacts",
              "FLIP_FILE_ROOT": work / "files", "FLIP_FILE_MOUNTS": work / "mounts", "FLIPUI_EVENTS": work / "events",
              "FLIP_T9_DICT": bench.dictionary / "t9-en.tsv", "FLIPUI_JOB_LOG": work / "jobs.log", "FLIPUI_STATE_DUMP": work / "state.jsonl",
              "FLIPUI_DEVICE_LOG": work / "device.log", "FLIP_SETTINGS_DIR": settings, "FLIPUI_TIMEZONE_DIR": zone_dir,
              "FLIPUI_KEYSCRIPT": journey.keys, "FLIPUI_EXIT_AFTER": seconds}
    if journey.clock:
        values["FLIPUI_ALARM_CLOCK"] = journey.clock
    if journey.timer_clock:
        values["FLIPUI_TIMER_CLOCK"] = journey.timer_clock
    if theme == "dark":
        values["FLIPUI_THEME"] = "dark"
    command = harness.SANDBOX + ["--bind", str(work), str(work), "--ro-bind", str(bench.dictionary), str(bench.dictionary)]
    for name, value in values.items():
        command += ["--setenv", name, str(value)]
    pending = sorted([(ms, "event", line) for ms, line in journey.events] +
                     ([(journey.zone_swap[0], "zone", journey.zone_swap[1])] if journey.zone_swap else []))
    with harness.host_slot():
        process = subprocess.Popen(command + ["qemu-arm", str(work / "flip-ui")], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        started = time.monotonic()
        def feed():
            for ms, kind, text in pending:
                delay = ms / 1000 - (time.monotonic() - started)
                if delay > 0:
                    time.sleep(delay)
                if kind == "event":
                    with open(work / "events", "a") as stream:
                        stream.write("%d %s\n" % (time.time(), text))
                else:                                          # the zone file is replaced, as flip-nitz does it
                    shutil.copy("/usr/share/zoneinfo/" + text, zone_dir / ".localtime.new")
                    os.replace(zone_dir / ".localtime.new", zone_dir / "localtime")
        feeder = threading.Thread(target=feed, daemon=True); feeder.start()
        try:
            _, error = process.communicate(timeout=seconds + 30)
            status = "ok" if process.returncode == 0 else "exit %d" % process.returncode
        except subprocess.TimeoutExpired:
            process.kill(); process.communicate(); status = "stopped responding"; error = b""
    def read(path):
        try:
            return path.read_text()
        except OSError:
            return ""
    states = []
    for line in read(work / "state.jsonl").splitlines():
        try:
            states.append(json.loads(line))
        except ValueError:
            pass
    outer = None
    if pictures:
        pictures.mkdir(parents=True, exist_ok=True)
        stem = pictures / ("%s-%s" % (journey.name, theme))
        for fb, out, shape in (("fb0", "main", "xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8"),
                               ("fb1", "outer", "xres=128 yres=128 xvirt=128 yvirt=128 xoff=0 yoff=0 bpp=16 line=256 r=11/5 g=5/6 b=0/5 a=0/0")):
            if (work / fb).exists():
                subprocess.run([sys.executable, str(ROOT / "tools/fb2png.py"), str(work / fb), "%s-%s.png" % (stem, out), shape], check=False)
        outer = "%s-outer.png" % stem
    result = Result(status, states, read(work / "device.log").splitlines(), read(work / "jobs.log").splitlines(),
                    read(settings / "alarms"), {p.name: read(p).strip() for p in settings.iterdir()}, outer)
    result.stderr = error.decode(errors="replace") if error else ""
    shutil.rmtree(work, ignore_errors=True)
    return result


# ---------------------------------------------------------------------------------------------------- journeys
def expect(condition, message, problems):
    if not condition:
        problems.append(message)


def check_create(r, p):
    s = r.state(3)
    expect(title(s) == "Clock" and "No alarms" in texts(s) and softkeys(s) == ("Settings", "New", "Back"), "empty list: %s %s" % (title(s), softkeys(s)), p)
    expect(title(r.state(5)) == "New alarm", "New opens the editor: %s" % title(r.state(5)), p)
    expect(title(r.state(6)) == "Set time" and softkeys(r.state(6)) == ("", "Select", "Back"), "Time opens Set time", p)
    s = r.state(10)
    expect(title(s) == "New alarm" and "7:30 AM" in texts(s), "typed 7 3 0: editor shows 7:30 AM: %s" % texts(s)[:12], p)
    s = r.state(29)
    expect(title(s) == "Clock" and any(t.startswith("7:30 AM") for t in texts(s)), "saved alarm listed: %s" % texts(s)[:12], p)
    expect(toast(s).startswith("Alarm set for 5 days, 1 hour, and "), "toast: %r" % toast(s), p)
    rows = r.alarms()
    a = rows.get(1, {})
    expect(len(rows) == 1 and a.get("hour") == 7 and a.get("minute") == 30 and a.get("days") == 2 and a.get("enabled") and
           not a.get("vibrate") and a.get("sound") == TONE2 and a.get("label", "").lower() == "gym" and a.get("state") == SET and
           a.get("at") == "2026-11-23 07:30", "store: %s" % rows, p)


def check_edit(r, p):
    expect(title(r.state(6)) == "Edit alarm", "Options > Edit: %s" % title(r.state(6)), p)
    a = r.alarms().get(1, {})
    expect(a.get("minute") == 35 and a.get("at") == "2026-11-18 06:35" and a.get("label") == "Work" and a.get("days") == 62,
           "edited minute saved, rest kept: %s" % a, p)
    expect(toast(r.state(15)) in ("Alarm set for 14 minutes from now", "Alarm set for 13 minutes from now"), "toast %r" % toast(r.state(15)), p)


def check_edit_discard(r, p):
    a = r.alarms().get(1, {})
    expect(a.get("minute") == 30 and a.get("at") == "2026-11-18 06:30", "Back discards the edit: %s" % a, p)
    expect(title(r.state(-1)) == "Clock", "back on the list", p)


def check_delete(r, p):
    s = r.state(7)
    expect(title(s) == "Delete this alarm?" and softkeys(s) == ("Delete", "", "Cancel") and "6:30 AM" in texts(s), "confirmation: %s %s" % (title(s), softkeys(s)), p)
    expect(title(r.state(8)) == "Delete this alarm?", "OK does nothing on the confirmation", p)
    expect(1 not in r.alarms() and len(r.alarms()) == 3, "deleted: %s" % sorted(r.alarms()), p)
    s = r.state(9)
    expect(toast(s) == "Alarm deleted" and not any(t.startswith("6:30 AM") for t in texts(s)), "list without it, toast %r" % toast(s), p)


def check_delete_cancel(r, p):
    expect(title(r.state(7)) == "Delete this alarm?", "asked first: %s" % title(r.state(7)), p)
    expect(1 in r.alarms() and len(r.alarms()) == 4, "Cancel keeps it", p)
    s = r.state(-1)
    expect(title(s) == "Clock" and any(t.startswith("6:30 AM") for t in texts(s)), "back on the list with it: %s" % texts(s)[:8], p)


def check_toggle(r, p):
    s = r.state(6)
    expect(toast(s).startswith("Alarm set for 3 days, 2 hours, and "), "on: toast %r" % toast(s), p)
    a = r.alarms().get(3, {})
    expect(not a.get("enabled") and a.get("state") == IDLE_STATE, "off again: %s" % a, p)
    expect(any(i.get("kind") == "switch" and i.get("on") is False for i in r.state(-1).get("items", [])), "a switch shows off", p)


def check_toggle_on(r, p):
    a = r.alarms().get(3, {})
    expect(a.get("enabled") and a.get("state") == SET and a.get("at") == "2026-11-21 09:00", "on: %s" % a, p)


def ringing(state, label="Work", time="6:30"):
    return title(state) == "Alarm" and softkeys(state)[:2] == ("Stop", "Snooze") and label in texts(state) and time in texts(state)


def check_ring_snooze_ring_stop(r, p):
    expect(ringing(r.state(1)) and softkeys(r.state(1))[2] == "Silence", "rings at 6:30: %s %s" % (title(r.state(1)), softkeys(r.state(1))), p)
    s = r.state(2)
    expect(title(s) != "Alarm" and toast(s) == "Snoozing for 10 minutes", "snoozed: %s %r" % (title(s), toast(s)), p)
    expect(ringing(r.state(3), time="6:40"), "rings again at 6:40 after the snooze: %s" % texts(r.state(3))[-8:], p)
    expect(title(r.state(-1)) != "Alarm", "Stop closed it", p)
    a = r.alarms().get(1, {})
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30" and not a.get("missed", "-") != "-", "next weekday: %s" % a, p)
    sounds = [line for line in r.jobs if line.startswith("flip-audio-native alarm ")]
    expect(sounds == ["flip-audio-native alarm " + TONE1] * 2, "alarm sound asked twice: %s" % sounds, p)
    expect(r.device_lines("audio alarm-stop") and r.device_lines("wake_lock flip-alarm") and r.device_lines("wake_unlock flip-alarm"),
           "sound stopped and wake lock taken and released: %s" % r.device[-6:], p)
    expect(len(r.device_lines("vibrate 500")) >= 5 and r.device[-1].endswith(("vibrate 0", "wake_unlock flip-alarm", "audio alarm-stop")),
           "vibrated while ringing, stopped after: %s" % r.device[-4:], p)


def check_lid(r, p):
    outer = r.outer
    expect(r.device_lines("wake_lock flip-alarm"), "wake lock taken with both displays dark", p)
    lines = [line.split(" ", 1)[1] for line in r.device]
    silenced = lines.index("audio alarm-stop") if "audio alarm-stop" in lines else -1
    expect(silenced > 0 and "vibrate 500" not in lines[silenced:] and "wake_unlock flip-alarm" in lines[silenced:],
           "volume key silences: %s" % lines[-8:], p)
    lit = r.state(2).get("displays", {})
    expect(lit.get("lid_closed") and lit.get("outer") is not False, "outer display still lit 16 s into the ring: %s" % lit, p)
    s = r.state(4)
    expect(ringing(s) and softkeys(s)[2] == "", "lid opened: ringing page, Silence gone: %s" % (softkeys(s),), p)
    a = r.alarms().get(1, {})
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30", "closing the lid stopped it: %s" % a, p)


def check_volume_snoozes(r, p):
    a = r.alarms().get(1, {})
    expect(a.get("state") == SNOOZED, "Volume buttons = Snooze: %s" % a, p)


def check_volume_stops(r, p):
    a = r.alarms().get(1, {})
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30", "Volume buttons = Stop: %s" % a, p)


def check_auto_silence(r, p):
    a = r.alarms().get(1, {})
    expect(ringing(r.state(1)), "rings", p)
    s = r.state(3)
    expect(title(s) == "Notifications" and "Missed alarm\n6:30 AM - Work" in texts(s), "Notifications row: %s" % texts(s)[:14], p)
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30", "after a miss the repeating alarm moves on: %s" % a, p)
    expect(a.get("missed") == "-", "Clear all clears the missed alarm: %s" % a.get("missed"), p)
    expect(r.device_lines("audio alarm-stop") and r.device_lines("wake_unlock flip-alarm"), "sound and wake lock released", p)


def check_call_snoozes(r, p):
    expect(ringing(r.state(1)), "rings", p)
    expect(title(r.state(2)) == "Incoming call", "the call page, not the alarm: %s" % title(r.state(2)), p)
    a = r.alarms().get(1, {})
    expect(a.get("state") == SNOOZED, "a call snoozes the alarm: %s" % a, p)
    expect(toast(r.state(3)) == "Snoozing for 10 minutes", "said after the call: %r" % toast(r.state(3)), p)


def check_alarm_during_call(r, p):
    expect(ringing(r.state(1)), "rings over the call: %s" % title(r.state(1)), p)
    starts = [i for i, line in enumerate(r.jobs) if line.startswith("flip-audio-native alarm ")]
    expect(len(starts) == 1, "sound asked once, after the call ended: %s" % r.jobs[-5:], p)
    expect(r.device_lines("vibrate 500"), "vibrates during the call", p)


def check_incoming_call_snoozes_new_alarm(r, p):
    a = r.alarms().get(1, {})
    expect(a.get("state") == SNOOZED, "due during an incoming call: snoozed at once: %s" % a, p)
    expect(not [s for s in r.states if title(s) == "Alarm" and softkeys(s)[0] == "Stop"], "no ringing page", p)
    expect(not r.device_lines("vibrate 500"), "no alarm vibration", p)


def check_missed_while_off(r, p):
    rows = r.alarms()
    expect(rows[1]["state"] == SET and rows[1]["at"] == "2026-11-19 06:30" and rows[1]["missed"] == "2026-11-18 06:30", "repeating: %s" % rows[1], p)
    expect(not rows[2]["enabled"] and rows[2]["missed"] == "2026-11-18 07:15", "single: off and missed: %s" % rows[2], p)
    s = r.state(-1)
    expect(sum(t.startswith("Missed alarm") for t in texts(s)) == 2, "two Missed alarm rows: %s" % texts(s)[:14], p)
    expect(not [x for x in r.states if title(x) == "Alarm" and softkeys(x)[0] == "Stop"], "nothing rings", p)


def check_late_start_rings(r, p):
    expect(ringing(r.state(0)), "started 10 s late: still rings (stock 15 s): %s" % title(r.state(0)), p)


def check_late_start_missed(r, p):
    expect(r.alarms()[1]["missed"] == "2026-11-18 06:30" and not ringing(r.state(0)), "started 20 s late: missed", p)


def check_restart_ringing(r, p):
    expect(ringing(r.state(0)), "a restart while ringing rings on: %s" % title(r.state(0)), p)
    expect(r.alarms()[1]["state"] == FIRING, "still ringing in the store", p)


def check_clock_back(r, p):
    a = r.alarms().get(4, {})
    expect(a.get("at") == "2026-11-17 22:00" and a.get("state") == SET, "clock set back a day: the earlier 22:00 is not skipped: %s" % a, p)


def check_zone_change(r, p):
    rows = r.alarms()
    expect(rows[2]["missed"] == "2026-11-18 07:15" and not rows[2]["enabled"], "7:15 passed in the new zone: missed: %s" % rows[2], p)
    expect(rows[4]["at"] == "2026-11-18 22:00" and rows[4]["state"] == SET, "22:00 keeps its wall time: %s" % rows[4], p)


def check_stop_key(r, p):
    expect(ringing(r.state(1)), "rings", p)
    a = r.alarms().get(1, {})
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30", "stopped: %s" % a, p)
    expect(title(r.state(-1)) in ("", "Clock") and not ringing(r.state(-1)), "page gone", p)


def check_dismiss_upcoming(r, p):
    expect(toast(r.state(5)) == "6:30 AM alarm dismissed", "toast %r" % toast(r.state(5)), p)
    a = r.alarms().get(1, {})
    expect(a.get("state") == SET and a.get("at") == "2026-11-19 06:30", "skips today's: %s" % a, p)


def check_settings(r, p):
    s = r.state(9)
    expect(title(s) == "Settings" and "Silence after" in texts(s) and "Snooze length" in texts(s) and "Volume buttons" in texts(s), "settings page", p)
    expect(r.settings.get("alarm_snooze") == "5", "Snooze length 5 saved: %s" % r.settings, p)


def check_unavailable(r, p):
    s = r.state(-1)
    expect("Alarms unavailable" in texts(s) and softkeys(s) == ("", "", "Back"), "unreadable store said: %s %s" % (texts(s)[-4:], softkeys(s)), p)
    expect(r.store == "garbage\n", "never overwritten", p)


def check_silence_softkey(r, p):
    s = r.state(2)
    expect(ringing(s) and softkeys(s)[2] == "", "Silence: page stays, key gone", p)
    lines = [line.split(" ", 1)[1] for line in r.device]
    i = lines.index("audio alarm-stop") if "audio alarm-stop" in lines else -1
    expect(i > 0 and "vibrate 500" not in lines[i:], "sound and vibration stop: %s" % lines[-5:], p)
    expect(r.alarms()[1]["state"] == FIRING, "still the ringing alarm until Stop, Snooze or its time", p)


# ---------------------------------------------------------------------------------------- timer, stopwatch
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()   # the boot the interface runs in (a seeded store's)
PIN = 1000000                                                       # FLIPUI_TIMER_CLOCK: the boot clock starts here
TIMER_TAB, STOPWATCH_TAB = "106:900", "106:900,106:900"             # Right from the Alarm tab
TONE_KITCHEN = "/usr/share/flip/ringtones/2.wav"


def store_fields(r, name):
    return r.settings.get(name, "").split()


def big(state):
    """The time a Timer or Stopwatch tab shows: the first text after the tab strip (the status bar has a time too)."""
    words = texts(state)
    return words[words.index("Stopwatch") + 1] if "Stopwatch" in words[:-1] else ""


def time_up(state):
    return title(state) == "Timer" and softkeys(state) == ("", "Stop", "") and "Time's up" in texts(state)


def check_timer_keys(r, p):
    s = r.state(4)
    expect(title(s) == "Clock" and "Timer" in texts(s) and softkeys(s) == ("Settings", "", "Back") and big(s) == "00h 00m 00s",
           "the Timer tab, nothing set: %s %s %s" % (title(s), softkeys(s), big(s)), p)
    s = r.state(6)
    expect(big(s) == "00h 00m 10s" and softkeys(s) == ("Settings", "Start", "Erase"), "typed 1 0: %s %s" % (big(s), softkeys(s)), p)
    expect(big(r.state(7)) == "00h 00m 01s", "Erase takes the last digit: %s" % big(r.state(7)), p)
    expect(big(r.state(8)) == "00h 00m 10s", "typed 0 again: %s" % big(r.state(8)), p)
    s = r.state(9)
    expect(softkeys(s) == ("Reset", "Pause", "Back") and big(s) in ("0:10", "0:09", "0:08"), "started: %s %s" % (big(s), softkeys(s)), p)
    s = r.state(10)
    expect(softkeys(s) == ("Reset", "Resume", "Back") and "Paused" in texts(s), "paused: %s %s" % (softkeys(s), texts(s)[-4:]), p)
    paused = big(s)
    expect(big(r.state(11)) == paused, "paused: the time stays (%s, then %s)" % (paused, big(r.state(11))), p)
    expect(softkeys(r.state(12)) == ("Reset", "Pause", "Back"), "resumed: %s" % (softkeys(r.state(12)),), p)
    s = r.state(-1)
    expect(softkeys(s) == ("Settings", "Start", "Back") and big(s) == "00h 00m 10s", "Reset: back to what was set: %s %s" % (big(s), softkeys(s)), p)
    f = store_fields(r, "timer")
    expect(f[:5] == ["timer", "1", "0", "10000", "10000"] and f[7] == "-", "the store after Reset: %s" % f, p)


def check_timer_rings(r, p):
    expect(not time_up(r.state(0)), "not before its end", p)                # the seeded timer has 2 s left at start
    s = r.state(1)
    expect(time_up(s) and "0:03" in texts(s), "Time's up when it ends: %s %s %s" % (title(s), softkeys(s), texts(s)[-4:]), p)
    sounds = [line for line in r.jobs if line.startswith("flip-audio-native alarm ")]
    expect(sounds == ["flip-audio-native alarm " + TONE_KITCHEN], "its sound (Kitchen Bell): %s" % sounds, p)
    expect(not time_up(r.state(-1)), "Stop closed it", p)
    expect(r.device_lines("audio alarm-stop") and r.device_lines("wake_lock flip-alarm") and r.device_lines("wake_unlock flip-alarm"),
           "sound stopped, the wake lock taken and released", p)
    f = store_fields(r, "timer")
    expect(f[:5] == ["timer", "1", "0", "3000", "3000"], "Stop: the timer is back to what was set: %s" % f, p)


def check_timer_silent(r, p):
    expect(time_up(r.state(1)), "Time's up: %s" % texts(r.state(1))[-4:], p)
    expect(not [line for line in r.jobs if line.startswith("flip-audio-native alarm ")], "Timer sound Silent: nothing played", p)
    expect(r.device_lines("vibrate"), "Timer vibrate On: it vibrates", p)


def check_timer_lid(r, p):
    expect(time_up(r.state(1)), "Time's up: %s" % texts(r.state(1))[-4:], p)
    f = store_fields(r, "timer")
    expect(f[2:3] == ["0"], "closing the flip stops it, as an alarm: %s" % f, p)


def check_timer_restart(r, p):
    s = r.state(4)
    # seeded "a minute ago" in another boot (when this list was made: a queued run waits): the wall clock counts, so
    # well under 5:00 and still running; the boot clock of this boot would have run it out long ago
    expect(re.fullmatch(r"[0-3]:[0-5]\d|4:00", big(s)) is not None, "after a restart the wall clock counts: %s" % big(s), p)
    expect(softkeys(s) == ("Reset", "Pause", "Back"), "still running: %s" % (softkeys(s),), p)


def check_timer_alarm_first(r, p):
    expect(ringing(r.state(1)), "the alarm rings over the timer: %s %s" % (title(r.state(1)), texts(r.state(1))[-4:]), p)
    expect(time_up(r.state(2)), "Stop on the alarm: the timer's Time's up follows: %s" % texts(r.state(2))[-4:], p)
    f = store_fields(r, "timer")
    expect(f[2:3] == ["0"], "then Stop stops the timer: %s" % f, p)


def check_stopwatch(r, p):
    s = r.state(5)
    expect(title(s) == "Clock" and "Stopwatch" in texts(s) and softkeys(s) == ("", "Start", "Back") and big(s) == "00:00.0",
           "the Stopwatch tab: %s %s %s" % (title(s), softkeys(s), big(s)), p)
    expect(softkeys(r.state(6)) == ("Lap", "Pause", "Back"), "running: %s" % (softkeys(r.state(6)),), p)
    s = r.state(9)
    expect("Lap 1" in texts(s) and "Lap 2" in texts(s), "two laps listed: %s" % texts(s)[-8:], p)
    expect(softkeys(r.state(-1)) == ("Reset", "Resume", "Back"), "paused: %s" % (softkeys(r.state(-1)),), p)
    f = store_fields(r, "stopwatch")
    expect(f[:3] == ["stopwatch", "1", "2"] and f[7] == "2" and int(f[3]) >= 1500, "paused with two laps stored: %s" % f, p)
    laps = [int(x) for x in f[8].split(",")] if len(f) > 8 and f[8] != "-" else []
    expect(len(laps) == 2 and 0 < laps[0] <= laps[1] <= int(f[3]), "laps in order, within the total: %s" % laps, p)


def check_stopwatch_reset(r, p):
    f = store_fields(r, "stopwatch")
    expect(f == ["stopwatch", "1", "0", "0", "0", "0", "-", "0", "-"], "Reset: nothing kept: %s" % f, p)
    expect(big(r.state(-1)) == "00:00.0" and softkeys(r.state(-1)) == ("", "Start", "Back"), "Reset shows 00:00.0: %s" % big(r.state(-1)), p)


def check_timer_settings(r, p):
    s = r.state(5)
    expect(title(s) == "Settings" and "Timer sound" in texts(s) and "Timer vibrate" in texts(s), "Settings from the Timer tab: %s" % texts(s)[-8:], p)
    expect(r.settings.get("timer_sound") == "0" and r.settings.get("timer_vibrate") == "1",
           "Timer sound Silent and Timer vibrate On saved: %s %s" % (r.settings.get("timer_sound"), r.settings.get("timer_vibrate")), p)


def check_tabs(r, p):
    alarm, timer_tab, stopwatch_tab = ("Options", "Change", "Back"), ("Settings", "", "Back"), ("", "Start", "Back")
    marks = [softkeys(r.state(i)) for i in range(3, 9)] + [softkeys(r.state(-1))]
    expect(marks == [alarm, timer_tab, stopwatch_tab, stopwatch_tab, timer_tab, alarm, alarm],
           "Alarm, Right, Right, Right (the last stays), Left, Left, Left (the first stays): %s" % marks, p)
    expect(all(title(r.state(i)) == "Clock" for i in range(3, 9)), "one title, Clock", p)


W = lambda ms: "0:%d" % ms                                    # wait: a key no screen uses
T9_GYM = "5:150,10:150,7:150"                                  # 4 9 6 in T9: "gym"
JOURNEYS = [
    Journey("create", ",".join([OPEN_CLOCK, W(500), "28:900", "28:900", "8:300", "4:300", "11:300", "28:900", "108,28:700", "108,28",
                                "158:700", "108,28:700", "108,28:700", "108,28:300", "108,28:700", T9_GYM + ":400", "28:700", "139:600", W(1500)]),
            check_create, store=False, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("edit", ",".join([OPEN_CLOCK, "139:700", "108,28:900", "28:900", "106,108,108,108,108,108:300", "28:700", "139:600", W(1500)]),
            check_edit, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("edit-discard", ",".join([OPEN_CLOCK, "139:700", "108,28:900", "28:900", "106,108:300", "28:700", "158:1200"]),
            check_edit_discard, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("delete", ",".join([OPEN_CLOCK, "139:700", "108,108,28:900", "28:500", "139:600", W(1500)]), check_delete,
            clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("delete-cancel", ",".join([OPEN_CLOCK, "139:700", "108,108,28:900", "48:1000"]), check_delete_cancel,
            clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("toggle", ",".join([OPEN_CLOCK, "108,108:300", "28:900", "28:900"]), check_toggle, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("toggle-on", ",".join([OPEN_CLOCK, "108,108:300", "28:1200"]), check_toggle_on, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("ring-snooze-ring-stop", ",".join([W(8000), "28:2000", W(17000), "139:3000"]), check_ring_snooze_ring_stop,
            clock_script=clock((0, "2026-11-18 06:29:55"), (20000, "2026-11-18 06:39:56"))),
    Journey("silence-softkey", ",".join([W(7000), "48:1500", W(1500)]), check_silence_softkey,
            clock_script=clock((0, "2026-11-18 06:29:56"))),
    Journey("lid-closed-volume-silences-lid-stops", ",".join(["252=1:11000", W(12000), "115:2000", "252=0:2000", "252=1:2000"]), check_lid,
            clock_script=clock((0, "2026-11-18 06:29:52"))),
    Journey("volume-snoozes", ",".join(["252=1:11000", "115:2000"]), check_volume_snoozes, settings={"alarm_volume_keys": 1},
            clock_script=clock((0, "2026-11-18 06:29:52"))),
    Journey("volume-stops", ",".join(["252=1:11000", "114:2000"]), check_volume_stops, settings={"alarm_volume_keys": 2},
            clock_script=clock((0, "2026-11-18 06:29:52"))),
    Journey("auto-silence-missed", ",".join([W(6000), W(9000), "139:1200", "139:1500"]), check_auto_silence, settings={"alarm_silence": 1},
            clock_script=clock((0, "2026-11-18 06:29:57"), (9000, "2026-11-18 06:30:57"))),
    Journey("call-snoozes", ",".join([W(7000), W(3000), W(4000), W(3000)]),   # 14 s: the 2.5 s toast after the 13 s end (an unanswered call's page closes at once since 9ffe360)
            check_call_snoozes, events=[(9000, INCOMING), (13000, "+FLIPCALL: idle")],
            clock_script=clock((0, "2026-11-18 06:29:56"))),
    Journey("alarm-during-call", ",".join([W(8000), W(8000)]), check_alarm_during_call,
            events=[(2000, CONNECTED), (10000, "+FLIPCALL: idle")], clock_script=clock((0, "2026-11-18 06:29:55"))),
    Journey("incoming-call-snoozes-new-alarm", ",".join([W(9000)]), check_incoming_call_snoozes_new_alarm,
            events=[(2000, INCOMING)], clock_script=clock((0, "2026-11-18 06:29:55"))),
    Journey("missed-while-off", ",".join([W(1500), "139:1500"]), check_missed_while_off, clock_script=clock((0, "2026-11-18 08:00"))),
    Journey("late-start-rings", W(2500), check_late_start_rings, clock_script=clock((0, "2026-11-18 06:30:10"))),
    Journey("late-start-missed", W(2500), check_late_start_missed, clock_script=clock((0, "2026-11-18 06:30:20"))),
    Journey("restart-while-ringing", W(2500), check_restart_ringing, clock_script=clock((0, "2026-11-18 06:33")),
            store_text="flip-alarms 1\n1\t6\t30\t62\t1\t1\t3\t-\t%d\t-\t%s\tWork\n" % (at("2026-11-18 06:30"), TONE1)),
    Journey("clock-set-back", W(4000), check_clock_back, clock_script=clock((0, "2026-11-18 06:20"), (1500, "2026-11-17 21:00"))),
    Journey("zone-change", W(5000), check_zone_change, clock_script=clock((0, "2026-11-18 06:20")), zone_swap=(2500, "Europe/London")),
    Journey("end-key-stops", ",".join([W(7000), "116=1:80,116=0:1500"]), check_stop_key, clock_script=clock((0, "2026-11-18 06:29:56"))),
    Journey("back-key-stops", ",".join([W(7000), "158:1500"]), check_stop_key, clock_script=clock((0, "2026-11-18 06:29:56"))),
    Journey("dismiss-upcoming", ",".join([OPEN_CLOCK, "139:700", "28:500", W(1500)]), check_dismiss_upcoming, clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("settings", ",".join([OPEN_CLOCK, "139:700", "108,108,108,108,28:900", "108:300", "28:500", "103:300", "28:900"]), check_settings,
            clock_script=clock((0, "2026-11-18 06:20"))),
    Journey("store-unavailable", ",".join([OPEN_CLOCK, "28:800", "139:800"]), check_unavailable, store_text="garbage\n"),
    Journey("timer-keys", ",".join([OPEN_CLOCK, TIMER_TAB, "2:300", "11:300", "48:300", "11:300", "28:1500", "28:1200", W(1200),
                                    "28:900", "139:900"]), check_timer_keys, store=False),
    Journey("timer-rings-stop", ",".join([W(3500), "28:1500"]), check_timer_rings, store=False, timer_clock="%d+" % PIN,
            settings={"timer": "timer 1 1 3000 3000 %d 1795000000000 %s" % (PIN - 1000, BOOT)}),
    Journey("timer-silent-vibrates", ",".join([W(3500), "158:1500"]), check_timer_silent, store=False, timer_clock="%d+" % PIN,
            settings={"timer": "timer 1 1 3000 3000 %d 1795000000000 %s" % (PIN - 1000, BOOT), "timer_sound": 0, "timer_vibrate": 1}),
    Journey("timer-lid-stops", ",".join([W(3500), "252=1:1500"]), check_timer_lid, store=False, timer_clock="%d+" % PIN,
            settings={"timer": "timer 1 1 3000 3000 %d 1795000000000 %s" % (PIN - 1000, BOOT)}),
    Journey("timer-after-restart", ",".join([OPEN_CLOCK, TIMER_TAB, W(500)]), check_timer_restart, store=False,
            settings={"timer": "timer 1 1 300000 300000 5 %d 0f1e2d3c-aaaa-4bbb-8ccc-000000000009" % ((time.time() - 60) * 1000)}),
    Journey("timer-waits-for-alarm", ",".join([W(10000), "139:2000", "28:1500"]), check_timer_alarm_first,
            clock_script=clock((0, "2026-11-18 06:29:55")), timer_clock="%d+" % PIN,
            settings={"timer": "timer 1 1 9000 9000 %d 1795000000000 %s" % (PIN, BOOT)}),
    Journey("stopwatch-laps", ",".join([OPEN_CLOCK, STOPWATCH_TAB, "28:1500", W(300), "139:600", "139:600", W(300), "28:900"]),
            check_stopwatch, store=False),
    Journey("stopwatch-reset", ",".join([OPEN_CLOCK, STOPWATCH_TAB, "139:900"]), check_stopwatch_reset, store=False,
            settings={"stopwatch": "stopwatch 1 2 83400 0 0 - 2 30500,61200"}),
    Journey("tabs", ",".join([OPEN_CLOCK, "106:900", "106:900", "106:900", "105:900", "105:900", "105:900"]), check_tabs),
    Journey("timer-settings", ",".join([OPEN_CLOCK, TIMER_TAB, "139:900", "108,108,108:300", "28:500", "103,103:300", "28:900",
                                        "108:300", "28:500", "108:300", "28:900"]), check_timer_settings, store=False),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--only", action="append")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--theme", default="light")
    parser.add_argument("--pictures")
    parser.add_argument("--list", action="store_true")
    options = parser.parse_args()
    if options.list:
        print("\n".join(j.name for j in JOURNEYS)); return 0
    if not shutil.which("qemu-arm") or not shutil.which("bwrap") or not Path(options.binary).is_file():
        print("qemu-arm, bwrap and a built interface are needed", file=sys.stderr); return 2
    chosen = [j for j in JOURNEYS if not options.only or j.name in options.only]
    bench = harness.Bench(options.binary)
    pictures = Path(options.pictures) if options.pictures else None
    with ThreadPoolExecutor(options.jobs) as pool:
        results = list(pool.map(lambda j: run(bench, j, options.theme, pictures), chosen))
    failed = 0
    for journey, result in zip(chosen, results):
        problems = []
        if result.status != "ok":
            problems.append("run: %s %s" % (result.status, result.stderr[-300:]))
        try:
            journey.check(result, problems)
        except (KeyError, IndexError, ValueError) as error:
            problems.append("check could not read the run: %r" % error)
        failed += bool(problems)
        print("%-40s %s" % (journey.name, "ok" if not problems else "FAILED"))
        for problem in problems:
            print("    " + problem)
    print("%d of %d journeys as required (%s)" % (len(chosen) - failed, len(chosen), options.theme))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
