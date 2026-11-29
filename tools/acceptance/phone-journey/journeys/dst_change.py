"""A daylight-saving change on the phone without waiting for one: the wall clock is set LEAD seconds
before the zone's next spring-forward, then before its next fall-back, and let cross each. The zone is the phone's
own when it has both changes in the coming 400 days (data-driven: any country), else America/New_York for the run.
At each change:
- an alarm of the run, made in Clock at the current minute (a day or an hour away, never reached in the run): the
  interface's armed deadline (its wake-up timer, read from the kernel: /proc/PID/fdinfo) and the store's instance are
  the stock rule's (alarm_rules.c: a time that occurs twice is the later one; one skipped moves on by the gap), and
  the deadline is the same instant after the change. The interface's timerfds (build/gui): the alarm's is its only
  CLOCK_REALTIME_ALARM one (clock.c timer_init; arm(): TFD_TIMER_ABSTIME | TFD_TIMER_CANCEL_ON_SET), the timer's its
  only boot-clock one (countdown_start: CLOCK_BOOTTIME_ALARM; countdown_arm: relative), and the clock-change watch is
  CLOCK_REALTIME with the alarm's flags a year ahead (platform.c clock_init, clock_arm); the power-on alarm
  (CLOCK_POWER_OFF_ALARM) is closed as soon as it is set. Every reading lists all of them in the steps; without a
  CLOCK_REALTIME_ALARM timer (the plain-clock fallback) or with two, the alarm's cannot be singled out: a failure;
- the status-bar clock: the new offset's time after the change, never the old one's (and the old one's before it);
- a text sent to the far end before and one after the change: in the conversation (flip-message thread-ui, what the
  interface draws, and the screen) in sending order, each with its own offset's time;
- the call log: the same calls in the same order at the run's time, and byte for byte the same list afterwards;
- a 30-minute timer and the stopwatch, started before the clock was first set: after both changes and both clock
  sets the timer's wake-up timer (the boot clock) has exactly what the time since its start leaves, and the stopwatch
  shows the time that went by on this host's monotonic clock (each within 3 s).

Time sources and how they are put back. Before anything is changed, a record of the run is written on the phone
(/var/lib/flip/.dst-journey.json, root only, created exclusively and synced: a second run cannot start while it is
there): the boot, the wall clock's offset from the boot clock (CLOCK_BOOTTIME counts suspend and is never set), the
two switches Automatic date & time and Automatic time zone (/etc/flip/auto_time, auto_time_zone), the zone
(/etc/localtime's link and its times, /etc/timezone), the Clock stores (alarms, timer, stopwatch) and the sound
settings Phone.silent() turns off and back on (written while the clock is moved): each file's bytes, mode, owner,
modification and access times, or absent. Then both switches are turned off for the run, so neither the network's
time (NITZ: flip-rild runs flip-nitz --apply, which then sets nothing) nor Wi-Fi's (flip-nitz --sntp) can move the
clock during it; the clock is set with clock_settime only, never the hardware clock (RTC), so a restart at any point
comes back with the true time.
At the end, and whatever happened (a failure, Ctrl-C), RESTORE puts back: the Clock stores (and restarts the interface
when one differed, so it holds them), the wall clock (boot clock + recorded offset: exact, no network needed), the
zone's link and description, the switches and sound settings byte for byte, and, when Automatic date & time was on,
runs flip-nitz --apply --replay (the last network signal, if under an hour old, as Settings does when the switch is
turned on); last, every file's (and the zone link's) modification and access times as recorded, so nothing written
under the moved clock keeps a future time. It is then verified against this host's clock (NTP-synchronised, within
2 s), the RTC against its own offset at the start, every file against the record (bytes, mode, owner, modification
time; the access time is put back but not compared: reading a file to compare it may move it); only then is the
record removed. A watchdog of the run on the phone (its own folder in /run, its life bounded by timeout(1)) runs the
same RESTORE by itself LIFE seconds after the start unless the host has finished, so a host that dies does not leave
the phone on a false time. After a phone restart mid-run (no watchdog), the clock is right (RTC) but the switches are
off: the next run refuses until FLIP_DST_RESTORE=1 journey.py dst_change puts the record back and removes it.
FLIP_DST_TOUCH_FUTURE=1 journey.py dst_change (a repair, for files a run before times were kept left in the future):
with the phone's clock the network's (this host's, within 2 s) and no run's record on the phone, sets to now the
modification time (and the access time, if also ahead) of each file of the set above whose modification time is
ahead of now; prints their names; changes nothing else.

Admission (nothing is changed otherwise): the far end runs and its number is set up; the phone is on its main root
and on no call; this host's clock is NTP-synchronised and the phone's agrees with it within 2 s (so the time put
back is the network's time: otherwise refused); Clock has no alarm (an owner's alarm would be moved or marked missed
by the clock set), its timer is idle and its stopwatch reset; flip-nitz is installed; the zone in use is a tz database
link; the message store passes its integrity check; no earlier run's record is on the phone; the phone's tz database
gives the same offsets around both changes as this host's.

Not covered: an alarm ringing at the changed wall time (the phone stays silent: the deadline is read, not reached);
a call across the change (the call timer: monotonic, docs/platform/ui-time.md; the phone is not rung); new call-log
rows at the run's time; the outer display; suspend across the change (this development phone does not suspend).
Published: the alarm list with the run's own alarm (synthetic). The conversation shows a real number: not published."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import os
import re
import secrets
import shlex
import subprocess
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import journey as j

spc = j.load("sms_power_cut")            # store readers, the call rule, a relay killer, own-row removal
isd = j.load("interrupted_send")         # the far end's number, a command observed on the phone, the conversation
tm = j.load("timer")                     # Clock's Timer tab and its stores

RECORD = "/var/lib/flip/.dst-journey.json"
PLACES = "/run/flip-dst"                 # + "-RUN/": the watchdog's folder
LIFE = 1800                              # s after the start: the watchdog restores everything by itself
LEAD = 150                               # s before a change the clock is set to
FALLBACK_ZONE = "America/New_York"
SWITCHES = ("auto_time", "auto_time_zone")
STORES = ("alarms", "timer", "stopwatch")
SOUNDS = tuple(j.Phone.SOUNDS)            # Phone.silent() writes them off and back (under the run's clock)
CLOCK_REALTIME, CLOCK_BOOTTIME, CLOCK_REALTIME_ALARM, CLOCK_BOOTTIME_ALARM = 0, 7, 8, 9
CLOCK_NAMES = {CLOCK_REALTIME: "REALTIME", 1: "MONOTONIC", CLOCK_BOOTTIME: "BOOTTIME", CLOCK_REALTIME_ALARM: "REALTIME_ALARM",
               CLOCK_BOOTTIME_ALARM: "BOOTTIME_ALARM", 12: "POWER_OFF_ALARM"}
ABSOLUTE_SET = 3                          # TFD_TIMER_ABSTIME | TFD_TIMER_CANCEL_ON_SET ("settime flags: 03")
TIMER_DIGITS, TIMER_S = "3000", 1800      # typed hhmmss from the right: 30 minutes
SLACK = 3                                 # s: a key press and a store write, on the phone and over the cable


# ------------------------------------------------------------------------------------------ host-side rules
def transitions(zone, start, days=400):
    """The zone's offset changes from START (Unix s) for DAYS: [(instant, offset before, offset after)] in seconds."""
    tz = ZoneInfo(zone)
    def offset(t):
        return int(datetime.fromtimestamp(t, tz).utcoffset().total_seconds())
    found, t = [], int(start)
    previous = offset(t)
    for _ in range(days * 24):
        step = t + 3600
        now = offset(step)
        if now != previous:
            low, high = t, step
            while high - low > 1:
                middle = (low + high) // 2
                low, high = (middle, high) if offset(middle) == previous else (low, middle)
            found.append((high, previous, now))
            previous = now
        t = step
    return found


def choose(zone, now):
    """The run's zone and its next spring-forward and fall-back after NOW: {"zone", "change_zone", "spring", "fall"},
    each change (instant, offset before, offset after). The phone's zone when it has both, else FALLBACK_ZONE."""
    for name, change in ((zone, False), (FALLBACK_ZONE, True)):
        if not name or (change and name == zone):
            continue
        try:
            found = transitions(name, now)
        except (ValueError, OSError, KeyError):
            continue
        spring = next((t for t in found if t[2] > t[1]), None)
        fall = next((t for t in found if t[2] < t[1]), None)
        if spring and fall:
            return {"zone": name, "change_zone": change, "spring": spring, "fall": fall}
    raise j.JourneyError("no zone with daylight saving time is known on this host")


def zone_of(link):
    """The tz database name a /etc/localtime link names, or None."""
    name = (link or "").partition("zoneinfo/")[2]
    return name if re.fullmatch(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*", name) else None


def wall(instant, offset):
    return datetime.fromtimestamp(int(instant) + offset, timezone.utc)


def clock_text(instant, offset, h24):
    """The status bar's time at INSTANT in OFFSET (shell_format_time: %H:%M, or %I:%M without its leading 0)."""
    text = wall(instant, offset).strftime("%H:%M" if h24 else "%I:%M")
    return text if h24 or text[0] != "0" else text[1:]


def list_time(instant, offset, h24):
    """A message's time today in a conversation (list_time.timestamp, compact)."""
    text = wall(instant, offset).strftime("%H:%M" if h24 else "%I:%M %p")
    return text if h24 or text[0] != "0" else text[1:]


def expected_alarm(now, hour, minute, zone):
    """When a single alarm at HOUR:MINUTE made at NOW rings (alarm_rules.c alarm_next + alarm_resolve): today, else
    tomorrow; a wall time that occurs twice is the later instant, one that does not exist moves on by the gap."""
    tz = ZoneInfo(zone)
    def resolve(day):
        candidates = []
        for fold in (0, 1):
            instant = datetime(day.year, day.month, day.day, hour, minute, fold=fold, tzinfo=tz).timestamp()
            back = datetime.fromtimestamp(instant, tz)
            candidates.append((int(instant), (back.date(), back.hour, back.minute) == (day, hour, minute)))
        valid = [instant for instant, same in candidates if same]
        return max(valid) if valid else max(instant for instant, _ in candidates)
    today = datetime.fromtimestamp(now, tz).date()
    at = resolve(today)
    return at if at > now else resolve(today + timedelta(days=1))


def timer_text(timers):
    """Every timerfd of a TIMERS reading, for the steps: descriptor, clock, settime flags, time left, interval, ticks."""
    return "; ".join(f"fd {t['fd']} {CLOCK_NAMES.get(t['clock'], t['clock'])} flags 0{t['flags']:o} " +
                     (f"{t['left']:.1f} s left" if t["left"] > 0 else "unarmed") +
                     (f" every {t['interval']:g} s" if t["interval"] else "") + f" ticks {t['ticks']}"
                     for t in sorted(timers, key=lambda t: t["fd"])) or "none"


def the_one(reading, what, timers, flags):
    """The one timer in TIMERS (WHAT it is, for the failure), armed with FLAGS: seconds left, or None if unarmed."""
    if len(timers) != 1:
        raise j.JourneyError(f"{what} cannot be singled out ({len(timers)} candidates): {timer_text(reading['timers'])}")
    if timers[0]["left"] <= 0:
        return None
    if timers[0]["flags"] != flags:
        raise j.JourneyError(f"{what} is armed with settime flags 0{timers[0]['flags']:o}, not 0{flags:o}: "
                             f"{timer_text(reading['timers'])}")
    return timers[0]["left"]


def alarm_deadline(reading):
    """The instant the interface's alarm wake-up timer is armed for, from a TIMERS reading; None if unarmed. It is the
    interface's one CLOCK_REALTIME_ALARM timerfd (clock.c timer_init; no other is made on that clock), armed absolute
    and cancelled by a clock set (arm()). Without one the alarm's would be CLOCK_REALTIME (plat_wake_timer's fallback),
    which the clock-change watch also is, with the same flags (platform.c clock_arm): it cannot be told apart."""
    alarm = [t for t in reading["timers"] if t["clock"] == CLOCK_REALTIME_ALARM]
    if not alarm:
        raise j.JourneyError("the interface has no CLOCK_REALTIME_ALARM timer: its alarm timer cannot be told from its "
                             f"clock-change watch (both CLOCK_REALTIME, flags 03): {timer_text(reading['timers'])}")
    left = the_one(reading, "the interface's alarm timer (CLOCK_REALTIME_ALARM)", alarm, ABSOLUTE_SET)
    return None if left is None else reading["realtime"] + left


def countdown_left(reading):
    """Seconds left on the interface's timer wake-up, from a TIMERS reading; None if unarmed. It is the interface's one
    boot-clock timerfd (clock.c countdown_start: CLOCK_BOOTTIME_ALARM, or CLOCK_BOOTTIME without a wake-up clock),
    armed relative (countdown_arm: flags 0)."""
    boot = [t for t in reading["timers"] if t["clock"] in (CLOCK_BOOTTIME_ALARM, CLOCK_BOOTTIME)]
    return the_one(reading, "the interface's timer (the boot clock)", boot, 0)


def network_clock(host):
    """Why the phone's clock is not known to be the network's (HOST: host_clock), or None."""
    if host.get("ntp") != "yes":
        return "this host's clock is not NTP-synchronised"
    if host.get("offset") is None or abs(host["offset"]) > 2 + host.get("uncertainty", 0):
        return "the phone's clock differs from this host's by more than 2 s"
    return None


def refusal(facts, host):
    """Why this run must not start (FACTS read on the phone, HOST: this host's clock against it), or None."""
    if facts.get("calls"):
        return f"the phone is not idle ({facts['calls'] if facts['calls'] in spc.NOT_IDLE else 'not known'})"
    if facts.get("root") != "main":
        return "the phone is not on its main root"
    if facts.get("record"):
        return (f"an earlier run's time record is on the phone ({RECORD}): put it back first with "
                "FLIP_DST_RESTORE=1 journey.py dst_change")
    if off := network_clock(host):
        return (off + ": the phone's clock is not known to be the network's time, so it could not be "
                "put back as it should be")
    if facts.get("alarms") != 0:
        return ("Clock has alarms (or its store is unreadable): the clock set would move them or mark them missed"
                if facts.get("alarms") else "Clock's alarm store is unreadable")
    if facts.get("timer") != "0" or facts.get("stopwatch") != "0":
        return "Clock's timer is not idle or its stopwatch not reset"
    kept = [was for group in ("switches", "stores", "sounds") for was in (facts.get(group) or {}).values()] + \
        [facts.get("timezone")]
    if not all(facts.get(group) for group in ("switches", "stores", "sounds")) or ["unsafe"] in kept:
        return "a file to put back (a switch, a Clock store, a sound setting, the zone description) is not a plain file"
    if not facts.get("nitz"):
        return "flip-nitz is not installed (the zone and Automatic date & time could not be handled)"
    if not zone_of(facts.get("link")):
        return "the zone in use is not a tz database link"
    if facts.get("integrity") != "ok":
        return "the message store's state is unknown (unreadable, or it fails its integrity check)"
    if not isinstance(facts.get("offset"), (int, float)) or not facts.get("boot"):
        return "the phone's boot clock could not be read"
    return None


# ------------------------------------------------------------------------------------------ phone-side scripts
# a file as held: [mode, base64 bytes, "uid:gid", modification ns, access ns] (the times before it is read), None when
# absent, ["unsafe"] when not a plain file. same(): the bytes, mode, owner and (TIMES) the modification time; a record
# made before times were kept has none to compare. The access time is put back but not compared (relatime: reading the
# file to compare it may move it).
HELD = r'''import base64, os, stat
def held(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return ["unsafe"]
    with open(path, "rb") as source:
        return ["%o" % stat.S_IMODE(st.st_mode), base64.b64encode(source.read()).decode(), "%d:%d" % (st.st_uid, st.st_gid),
                st.st_mtime_ns, st.st_atime_ns]
def same(now, was, times=True):
    if now is None or was is None or now == ["unsafe"] or was == ["unsafe"]:
        return now == was
    return now[:3] == was[:3] and (not times or len(was) < 4 or now[3] == was[3])
'''
NAMES = f"SWITCHES, STORES, SOUNDS, RECORD = {SWITCHES!r}, {STORES!r}, {SOUNDS!r}, {RECORD!r}\n"
# admission facts (ROOT: "/"; a fixture folder in the host tests); no content leaves but the files to put back
FACTS = NAMES + spc.CALLS + HELD + r'''import json, sqlite3, sys, time
root = sys.argv[1]
def at(path):
    return os.path.join(root, path.lstrip("/"))
facts = {"calls": calls_busy()}
try:
    facts["root"] = open(at("/run/flip-root")).read().strip()
except OSError:
    facts["root"] = None
facts["switches"] = {name: held(at("/etc/flip/" + name)) for name in SWITCHES}
facts["stores"] = {name: held(at("/etc/flip/" + name)) for name in STORES}
facts["sounds"] = {name: held(at("/etc/flip/" + name)) for name in SOUNDS}
try:
    facts["link"] = os.readlink(at("/etc/localtime"))
    link = os.lstat(at("/etc/localtime"))
    facts["link_times"] = [link.st_mtime_ns, link.st_atime_ns]
except OSError:
    facts["link"] = facts["link_times"] = None
facts["timezone"] = held(at("/etc/timezone"))
def text(name, absent):
    kept = facts["stores"][name]
    if kept is None:
        return absent
    return None if kept == ["unsafe"] else base64.b64decode(kept[1]).decode(errors="replace")
alarms = text("alarms", "flip-alarms 1\n")
lines = (alarms or "").split("\n")
facts["alarms"] = sum(1 for line in lines[1:] if line.strip()) if lines[0] == "flip-alarms 1" else None
for name in ("timer", "stopwatch"):
    fields = (text(name, "%s 1 0" % name) or "").split()
    facts[name] = fields[2] if len(fields) > 2 and fields[0] == name else None
facts["nitz"] = os.access(at("/usr/local/sbin/flip-nitz"), os.X_OK)
facts["record"] = os.path.lexists(at(RECORD))
try:
    facts["time_format"] = open(at("/etc/flip/time_format")).read().strip()
except OSError:
    facts["time_format"] = "12"
try:
    d = sqlite3.connect("file:%s?mode=ro" % at("/var/lib/flip/messages.sqlite"), uri=True)
    facts["integrity"] = d.execute("PRAGMA integrity_check").fetchone()[0]
    d.close()
except sqlite3.Error:
    facts["integrity"] = None
try:
    facts["rtc"] = int(open("/sys/class/rtc/rtc0/since_epoch").read())
except (OSError, ValueError):
    facts["rtc"] = None
facts["boot"] = open("/proc/sys/kernel/random/boot_id").read().strip()
boot, real = time.clock_gettime(time.CLOCK_BOOTTIME), time.time()
facts["realtime"], facts["offset"] = real, real - boot
print(json.dumps(facts))
'''
# the record, written once: exclusively (a second run is refused while it is there), root only, synced with its folder
MAKE_RECORD = r'''import os, sys
path, data = sys.argv[1], sys.stdin.buffer.read()
try:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
except FileExistsError:
    print("UNRESOLVED")
    sys.exit(0)
try:
    os.write(descriptor, data)
    os.fsync(descriptor)
finally:
    os.close(descriptor)
folder = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
os.fsync(folder)
os.close(folder)
print("MADE")
'''
# put everything of the record back: `restore RECORD ROOT` prints its report; `watch RECORD ROOT PLACE DEADLINE` waits
# for PLACE/done (the host finished: nothing done) or the boot clock's DEADLINE (then restores, report in
# PLACE/restored); `future RECORD ROOT` (no RECORD there: refused) sets to now the modification time of each file of
# the tracked set that is ahead of now (and its access time, if also ahead), and prints their names. Under a fixture ROOT (host tests) the clocks, the clock set and the interface restart are files
# in ROOT/fixture; flip-nitz is ROOT's.
RESTORE = NAMES + HELD + r'''import json, subprocess, sys, time
command, record, root = sys.argv[1], sys.argv[2], sys.argv[3]
fixture = root != "/"
def at(path):
    return os.path.join(root, path.lstrip("/"))
def realtime_ns():
    return int(round(clocks()[2] * 1e9)) if fixture else time.time_ns()
def clocks():
    if fixture:
        with open(at("/fixture/clocks.json")) as source:
            kept = json.load(source)
        return kept["boot"], kept["boottime"], kept["realtime"]
    with open("/proc/sys/kernel/random/boot_id") as source:
        boot = source.read().strip()
    return boot, time.clock_gettime(time.CLOCK_BOOTTIME), time.time()
def set_realtime(target):
    if fixture:
        with open(at("/fixture/clock-set"), "w") as out:
            out.write("%.3f\n" % target)
    else:
        time.clock_settime(time.CLOCK_REALTIME, target)
def restart_interface():
    if fixture:
        with open(at("/fixture/interface-restarted"), "a") as out:
            out.write("1\n")
    else:
        subprocess.run(["pkill", "-x", "flip-ui"], check=False)       # flip-session starts it again
def sync_folder(path):
    folder = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
    os.fsync(folder)
    os.close(folder)
def put(path, was):
    if was is None:
        if os.path.lexists(path):
            os.unlink(path)
            sync_folder(path)
        return
    temporary = path + ".dst-journey"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(descriptor, base64.b64decode(was[1]))
        os.fchmod(descriptor, int(was[0], 8))
        uid, gid = (int(x) for x in was[2].split(":"))
        os.fchown(descriptor, uid, gid)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.rename(temporary, path)
    sync_folder(path)
def link_of(path):
    try:
        return os.readlink(path)
    except OSError:
        return None
def files(kept):
    sounds = kept.get("sounds") or {}                   # a record from before they were kept: not put back
    return ([("/etc/flip/" + name, kept["stores"][name]) for name in STORES] + [("/etc/timezone", kept["timezone"])] +
            [("/etc/flip/" + name, kept["switches"][name]) for name in SWITCHES] +
            [("/etc/flip/" + name, sounds[name]) for name in SOUNDS if name in sounds])
def put_times(path, was):
    os.utime(path, ns=(was[4], was[3]), follow_symlinks=False)
def link_moved(kept):
    """The zone link's modification time is not the recorded one (no times recorded: not compared)."""
    times = kept.get("link_times")
    return bool(times) and os.lstat(at("/etc/localtime")).st_mtime_ns != times[0]
def restore(kept):
    report = {}
    # 1. Clock's stores first: the interface is restarted with them before the clock moves (no alarm of the run left
    #    to be marked missed or to ring)
    changed = [name for name in STORES if not same(held(at("/etc/flip/" + name)), kept["stores"][name], times=False)]
    for name in changed:
        put(at("/etc/flip/" + name), kept["stores"][name])
    if changed:
        restart_interface()
    report["stores"] = changed
    # 2. the wall clock: the boot clock carried the true time through the run (the RTC was never written)
    boot, boottime, realtime = clocks()
    if boot == kept["boot"]:
        target = boottime + kept["offset"]
        if abs(realtime - target) > 0.25:
            set_realtime(target)
            report["clock"] = "set"
        else:
            report["clock"] = "kept"
    else:
        report["clock"] = "another boot: the clock is the hardware clock's"
    # 3. the zone: its link (replaced in one rename, as flip-nitz does) and its description
    localtime = at("/etc/localtime")
    if link_of(localtime) != kept["link"]:
        temporary = localtime + ".dst-journey"
        if os.path.lexists(temporary):
            os.unlink(temporary)
        os.symlink(kept["link"], temporary)
        os.rename(temporary, localtime)
        sync_folder(localtime)
        report["zone"] = "put back"
    # 4. the zone description, the two switches and the sound settings, byte for byte
    for path, was in files(kept)[len(STORES):]:
        if not same(held(at(path)), was, times=False):
            put(at(path), was)
    # 5. Automatic date & time on again: the last network signal, while it is still a time source (an hour)
    switch = kept["switches"]["auto_time"]
    if switch is None or base64.b64decode(switch[1]).strip() != b"0":
        try:
            done = subprocess.run([at("/usr/local/sbin/flip-nitz"), "--apply", "--replay"], capture_output=True,
                                  text=True, timeout=30)
            words = dict(part.split("=", 1) for part in done.stdout.split() if "=" in part)
            report["replay"] = "exit %d clock=%s" % (done.returncode, words.get("clock", "-"))
        except (OSError, subprocess.SubprocessError):
            report["replay"] = "could not run"
    # 6. last, the times: what was written under the moved clock (by the run, by a put above) gets its own back
    report["times"] = []
    for path, was in files(kept):
        now = held(at(path))
        if now and now != ["unsafe"] and len(was or []) > 3 and not same(now, was):
            put_times(at(path), was)
            report["times"].append(path)
    if link_of(localtime) == kept["link"] and link_moved(kept):
        os.utime(localtime, ns=tuple(reversed(kept["link_times"])), follow_symlinks=False)
        report["times"].append("/etc/localtime")
    if report["times"]:
        os.sync()
    report["left"] = [path for path, was in files(kept) if not same(held(at(path)), was)]
    if link_of(localtime) != kept["link"] or link_moved(kept):
        report["left"].append("/etc/localtime")
    return report
def touch_future():
    if os.path.lexists(record):
        return {"refused": "record"}
    now, touched = realtime_ns(), []
    tracked = (["/etc/flip/" + name for name in STORES + SWITCHES + SOUNDS] + ["/etc/timezone", "/etc/localtime"])
    for path in tracked:
        try:
            st = os.lstat(at(path))
        except FileNotFoundError:
            continue
        plain = stat.S_ISREG(st.st_mode) or (path == "/etc/localtime" and stat.S_ISLNK(st.st_mode))
        if plain and st.st_mtime_ns > now:
            os.utime(at(path), ns=(min(st.st_atime_ns, now), now), follow_symlinks=False)
            touched.append(os.path.basename(path))
    if touched:
        os.sync()
    ahead = [os.path.basename(path) for path in tracked if os.path.lexists(at(path)) and
             os.lstat(at(path)).st_mtime_ns > now]
    return {"touched": touched, "ahead": ahead}
if command == "future":
    print(json.dumps(touch_future()))
    sys.exit(0)
with open(record) as source:
    kept = json.load(source)
if command == "watch":
    place, deadline = sys.argv[4], float(sys.argv[5])
    while not os.path.exists(os.path.join(place, "done")):
        if clocks()[1] >= deadline:
            report = restore(kept)
            with open(os.path.join(place, "restored"), "w") as out:
                out.write(json.dumps(report))
            break
        time.sleep(1)
else:
    print(json.dumps(restore(kept)))
'''
# the interface's timerfds (fdinfo: fs/timerfd.c timerfd_show; it_value is the time left):
# [{"fd", "clock", "flags", "left", "interval", "ticks"}], and the wall clock just after
TIMERS = r'''import json, os, re, sys, time
root = sys.argv[1]
def at(path):
    return os.path.join(root, path.lstrip("/"))
found = []
for entry in os.listdir(at("/proc")):
    try:
        if entry.isdigit() and open(at("/proc/%s/comm" % entry)).read().strip() == "flip-ui":
            found.append(entry)
    except OSError:
        pass
if len(found) != 1:
    print(json.dumps({"error": "%d interface processes" % len(found)}))
    sys.exit(0)
timers = []
for fd in os.listdir(at("/proc/%s/fd" % found[0])):
    try:
        if os.readlink(at("/proc/%s/fd/%s" % (found[0], fd))) != "anon_inode:[timerfd]":
            continue
        info = open(at("/proc/%s/fdinfo/%s" % (found[0], fd))).read()
    except OSError:
        continue
    clock = re.search(r"^clockid:\s*(\d+)", info, re.M)
    ticks = re.search(r"^ticks:\s*(\d+)", info, re.M)
    flags = re.search(r"^settime flags:\s*(\d+)", info, re.M)
    left = re.search(r"^it_value:\s*\((\d+),\s*(\d+)\)", info, re.M)
    interval = re.search(r"^it_interval:\s*\((\d+),\s*(\d+)\)", info, re.M)
    if clock and ticks and flags and left and interval:
        timers.append({"fd": int(fd), "clock": int(clock.group(1)), "flags": int(flags.group(1), 8),
                       "left": int(left.group(1)) + int(left.group(2)) / 1e9,
                       "interval": int(interval.group(1)) + int(interval.group(2)) / 1e9, "ticks": int(ticks.group(1))})
    else:
        print(json.dumps({"error": "a timerfd's fdinfo is not as fs/timerfd.c writes it"}))
        sys.exit(0)
print(json.dumps({"timers": timers, "realtime": time.time()}))
'''
# the zone's offsets at the given instants, by the phone's own tz database (glibc's, as the interface uses it)
ZONECHECK = r'''import os, sys, time
os.environ["TZ"] = ":" + sys.argv[1]
time.tzset()
print(" ".join(str(time.localtime(int(t)).tm_gmtoff) for t in sys.argv[2:]))
'''
# the shown time of the run's messages in their conversation (flip-message thread-ui: what the interface draws), and
# their order; the number comes on stdin, and nothing but the run's own identities, places and times comes back
THREAD = r'''import json, subprocess, sys
spec = json.loads(sys.stdin.readline())
thread = subprocess.run(["flip-message", "thread-for", spec["to"]], capture_output=True, text=True, timeout=60).stdout.strip()
rows = subprocess.run(["flip-message", "thread-ui", thread], capture_output=True, text=True, timeout=60).stdout.splitlines()
print(json.dumps([[place, fields[0], fields[3]] for place, fields in ((place, row.split("\t")) for place, row in
                  enumerate(rows)) if len(fields) > 3 and fields[0] in spec["ids"]]))
'''


# ------------------------------------------------------------------------------------------ on the phone
def host_clock(phone):
    """This host's NTP state and the phone's clock against this host's: {"ntp", "offset", "uncertainty"}."""
    try:
        ntp = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        ntp = "unknown"
    sent = time.time()
    said = phone.ssh("date +%s.%N", timeout=15).strip()
    back = time.time()
    try:
        return {"ntp": ntp, "offset": float(said) - (sent + back) / 2, "uncertainty": (back - sent) / 2}
    except ValueError:
        return {"ntp": ntp, "offset": None}


def phone_time(phone):
    return float(phone.ssh("date +%s.%N", timeout=15).strip())


def set_clock(phone, instant):
    """The wall clock (only: the RTC is never written) set to INSTANT, and read back."""
    phone.ssh(f"python3 -c 'import time; time.clock_settime(time.CLOCK_REALTIME, {instant:.3f})'")
    if abs(phone_time(phone) - instant) > 2:
        raise j.JourneyError("the phone's clock did not take the time set")


def expect_clock(phone, offset, other, h24, what, seconds=65):
    """The screen shows the time of OFFSET for the phone's clock at each look, never OTHER's (an offset). The minute
    is read again at every look (the bar is redrawn on its own tick, and the minute may roll while waiting)."""
    deadline = time.monotonic() + seconds
    while True:
        now = phone_time(phone)
        right, wrong = clock_text(now, offset, h24), clock_text(now, other, h24)
        shown = j.read(phone.screen())
        later = phone_time(phone)
        if right == clock_text(later, offset, h24) and j.shows(shown, right) and not j.shows(shown, wrong):
            phone.steps.append(f"saw the {what} time and not the other offset's")
            return
        if time.monotonic() > deadline:
            raise j.JourneyError(f"the status bar does not show the {what} time")
        time.sleep(1)


def wait_until(phone, instant):
    while (now := phone_time(phone)) < instant:
        time.sleep(min(5.0, instant - now))


def timers(phone):
    reading = json.loads(phone.ssh("python3 - /", stdin=TIMERS))
    if "error" in reading:
        raise j.JourneyError(f"the interface's timers could not be read ({reading['error']})")
    phone.steps.append(f"the interface's timerfds: {timer_text(reading['timers'])}")
    return reading


TABS = ("Alarm", "Timer", "Stopwatch")


def clock_tab(phone, tab):
    """Clock, on TAB: from whichever tab it opens on, Left twice (the first tab; Left does not wrap), then Right."""
    phone.home()
    phone.keys(f"{j.OK}:1500,{tm.MENU_CLOCK}:600,{j.OK}:2500,{j.LEFT}:600,{j.LEFT}:1200")
    for _ in range(TABS.index(tab)):
        phone.keys(f"{j.RIGHT}:1500")
    phone.expect(tab)


def our_alarm(phone):
    """The one alarm in the store: (hour, minute, its instance "YYYY-MM-DD HH:MM")."""
    lines = phone.ssh("cat /etc/flip/alarms 2>/dev/null; true").split("\n")
    rows = [line.split("\t") for line in lines[1:] if line.strip()]
    if lines[0] != "flip-alarms 1" or len(rows) != 1 or len(rows[0]) < 8:
        raise j.JourneyError("the alarm store does not hold exactly the run's alarm")
    alarm = rows[0]
    if alarm[3] != "0" or alarm[4] != "1" or alarm[6] != "1":
        raise j.JourneyError("the run's alarm is not a single, enabled, set alarm")
    return int(alarm[1]), int(alarm[2]), alarm[7]


def send(phone, number, text, earlier, own):
    """TEXT sent to the far end by flip-sms (the number on stdin only); its row joins OWN. Returns (identity, created)."""
    _, code, _ = isd.observed(phone, "-", ["flip-sms", "send", number, text])
    identity = isd.own_row(spc.rows(phone, "SELECT id, status FROM messages WHERE body=? AND direction='outgoing'",
                                    text), earlier, text)
    own[identity] = text
    return identity, float(spc.query(phone, "SELECT created FROM messages WHERE id=?", identity)), code


def cross(phone, plan, kind, h24, number, earlier, own, notes):
    instant, before, after = plan[kind]
    zone = plan["zone"]
    set_clock(phone, instant - LEAD)
    phone.steps.append(f"{kind}: the clock set {LEAD} s before the change (the wall clock only)")
    phone.home()
    expect_clock(phone, before, after, h24, "old offset's")
    phone.steps.append(f"{kind}: before the change the status bar shows the old offset's time")

    clock_tab(phone, "Alarm")
    phone.expect("Alarm", "No alarms", "New")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New alarm", "Time", "Save")
    phone.keys(f"{j.LEFT_SOFT}:400")
    made = phone_time(phone)
    phone.expect("Alarm set for", absent=("No alarms",), timeout=6)
    phone.publish(f"alarm-{kind}", "Alarm made just before the clocks go " + ("forward" if kind == "spring" else "back"))
    hour, minute, at = our_alarm(phone)
    expected = expected_alarm(int(made), hour, minute, zone)
    shown = datetime.fromtimestamp(expected, ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M")
    deadline = alarm_deadline(timers(phone))
    if at != shown or deadline is None or abs(deadline - expected) > 2:
        raise j.JourneyError(f"{kind}: the alarm's instance or armed deadline is not the stock rule's "
                             f"({'none' if deadline is None else round(deadline - expected)} s from it)")
    if expected - made < LIFE:
        raise j.JourneyError(f"{kind}: the run's alarm would ring within the run; nothing more is done")
    phone.steps.append(f"{kind}: the run's alarm is armed {round((expected - made) / 3600, 2)} h ahead, the stock rule's "
                       "instant across the change")

    first, created_first, code = send(phone, number, spc.fresh_text(phone, kind[0] + "1"), earlier, own)
    notes.append(f"{kind}: the text before the change: flip-sms exit {code}")
    if created_first >= instant:
        raise j.JourneyError(f"{kind}: the text meant for before the change was made after it (the run was slow)")
    wait_until(phone, instant + 3)
    phone.home()
    expect_clock(phone, after, before, h24, "new offset's")
    phone.steps.append(f"{kind}: after the change the status bar shows the new offset's time, not the old one's")
    second, created_second, code = send(phone, number, spc.fresh_text(phone, kind[0] + "2"), earlier, own)
    notes.append(f"{kind}: the text after the change: flip-sms exit {code}")

    spec = json.dumps({"to": number, "ids": [first, second]})
    listed = {identity: (place, time_shown) for place, identity, time_shown in
              json.loads(phone.ssh("python3 -c " + shlex.quote(THREAD), stdin=spec + "\n"))}
    wanted = {first: list_time(created_first, before, h24), second: list_time(created_second, after, h24)}
    if set(listed) != {first, second} or listed[first][0] >= listed[second][0]:
        raise j.JourneyError(f"{kind}: the two texts are not both in their conversation in the order they were sent")
    if any(listed[identity][1] != text for identity, text in wanted.items()):
        raise j.JourneyError(f"{kind}: a text's shown time is not its own offset's")
    isd.conversation(phone, own[second], own[first], *wanted.values(), peer=number)
    phone.steps.append(f"{kind}: the texts before and after the change are in sending order, each with its own "
                       "offset's time (thread-ui and the screen)")
    later = alarm_deadline(timers(phone))
    if later is None or abs(later - deadline) > 2:
        raise j.JourneyError(f"{kind}: the alarm's deadline moved across the change")

    clock_tab(phone, "Alarm")
    phone.expect("Alarm", "Options")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Edit", "Delete")
    # the menu opens on Edit; an alarm due within the hour also offers Dismiss first (stock's upcoming-alarm action,
    # found on the phone in the fall phase), so Delete is one or two rows down: move until it is focused, at most 3
    for _ in range(3):
        phone.keys(f"{j.DOWN}:400")
        if not j.seen(j.read_focused(phone.screen()), ["Delete"]):
            break
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete this alarm?", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Alarm deleted", "No alarms", timeout=5)
    phone.steps.append(f"{kind}: the alarm's deadline is the same instant after the change; the run's alarm deleted")
    spc.remove_own(phone, {first: own.pop(first), second: own.pop(second)})


def body(phone, plan, facts, number, own, notes):
    h24 = facts["time_format"] == "24"
    earlier = set(spc.fingerprints(phone))
    calls = phone.ssh("flip-call-log list-ui 0 2>/dev/null | sha256sum").split()[0]
    order = phone.call_log()
    clock_tab(phone, "Timer")
    phone.keys("".join(f"{j.digit(d)}:400," for d in TIMER_DIGITS).rstrip(","))
    phone.expect("30m", "Start")
    phone.keys(f"{j.OK}:300")
    timer_started = time.monotonic()
    tm.phase(phone, "timer", 1, "Start")
    phone.keys(f"{j.RIGHT}:1500")
    phone.expect("Stopwatch", "Start")
    phone.keys(f"{j.OK}:300")
    stopwatch_started = time.monotonic()
    tm.phase(phone, "stopwatch", 1, "Start")
    phone.steps.append("a 30-minute timer and the stopwatch started at the true time")

    for name in SWITCHES:
        was = facts["switches"][name]
        phone.setting_put(name, (was[0], b"0\n", was[2]) if was else ("600", b"0\n"))
    phone.steps.append("Automatic date & time and Automatic time zone off for the run")
    if plan["change_zone"]:
        if "tz=set" not in phone.ssh(f"flip-nitz --set-zone {plan['zone']}") and \
                zone_of(phone.ssh("readlink /etc/localtime").strip()) != plan["zone"]:
            raise j.JourneyError("the run's zone could not be set")
        phone.steps.append("the phone's zone has no daylight saving time: a zone with it set for the run")
    for kind in ("spring", "fall"):
        cross(phone, plan, kind, h24, number, earlier, own, notes)
        if phone.call_log() != order:
            raise j.JourneyError(f"{kind}: the call log's calls or their order changed at the run's time")
    phone.steps.append("the call log lists the same calls in the same order at the run's time")

    left = countdown_left(timers(phone))
    due = TIMER_S - (time.monotonic() - timer_started)
    if left is None or abs(left - due) > SLACK:
        raise j.JourneyError(f"the timer's wake-up is not what its time leaves ({'none' if left is None else round(left - due)} s off)")
    clock_tab(phone, "Timer")
    phone.keys(f"{j.LEFT_SOFT}:800")                                             # Reset
    tm.phase(phone, "timer", 0, "Reset")
    phone.steps.append("after two clock sets and two changes the timer has what its time leaves (the boot clock)")
    phone.keys(f"{j.RIGHT}:1500")
    phone.expect("Stopwatch", "Pause")
    phone.keys(f"{j.OK}:300")
    went = time.monotonic() - stopwatch_started
    tm.phase(phone, "stopwatch", 2, "Pause")
    kept = int(tm.stored(phone, "stopwatch")[3]) / 1000
    if abs(kept - went) > SLACK:
        raise j.JourneyError(f"the stopwatch counted {round(kept - went)} s more than went by")
    phone.keys(f"{j.LEFT_SOFT}:800")                                             # Reset
    tm.phase(phone, "stopwatch", 0, "Reset")
    phone.steps.append("the stopwatch counted the time that went by, through both clock sets and both changes")
    phone.home()
    return calls


def restore(phone, place):
    """RESTORE run by the host, and the watchdog in PLACE stopped (confirmed). (report, problems)."""
    problems = []
    report = {}
    try:
        report = json.loads(phone.ssh(f"python3 - restore {RECORD} /", stdin=RESTORE, timeout=90))
    except (j.JourneyError, subprocess.SubprocessError, ValueError):
        problems.append("the time sources could not be put back by the host (the watchdog does it by itself)")
    if place:
        try:
            phone.ssh(f": > {place}/done; true")
            if phone.ssh(f"python3 - {place}", stdin=spc.DISARM, timeout=30).split() != ["STOPPED"]:
                problems.append("the watchdog could not be confirmed stopped")
        except (j.JourneyError, subprocess.SubprocessError):
            problems.append("the watchdog could not be confirmed stopped")
    return report, problems


def verify(phone, report, rtc_offset):
    """Everything as the record holds it, the clock the network's (this host's, NTP) and the RTC never written."""
    problems = []
    if report.get("left") != []:
        problems.append("NOT PUT BACK: " + ", ".join(report.get("left") or ["the files could not be checked"]))
    off = network_clock(host_clock(phone))
    if off:
        problems.append(f"the phone's clock is not known to be the network's time after the run ({off})")
    if rtc_offset is not None:
        try:
            rtc, now = phone.ssh("cat /sys/class/rtc/rtc0/since_epoch; date +%s.%N").split()
            if abs((int(rtc) - float(now)) - rtc_offset) > 2:
                problems.append("the hardware clock moved during the run")
        except (j.JourneyError, ValueError):
            problems.append("the hardware clock could not be read after the run")
    return problems


def restore_left(phone):
    """FLIP_DST_RESTORE=1: an earlier run's record put back, verified, removed."""
    kept = phone.ssh(f"cat {RECORD} 2>/dev/null; true").strip()
    if not kept:
        raise j.JourneyError(f"there is no earlier run's record on the phone ({RECORD})")
    run = json.loads(kept).get("run", "")
    report, problems = restore(phone, f"{PLACES}-{run}" if re.fullmatch(r"[0-9a-f-]+", run) else None)
    problems += verify(phone, report, None)
    phone.steps.append(f"an earlier run's record put back: clock {report.get('clock', 'unknown')}, "
                       f"stores {report.get('stores', '?')}, replay {report.get('replay', '-')}, "
                       f"times {report.get('times', '?')}")
    if problems:
        raise j.JourneyError("; ".join(problems) + f"; the record is kept ({RECORD})")
    phone.ssh(f"rm -- {RECORD}")
    phone.steps.append("everything is as the record holds it; the record is removed")


def touch_future(phone):
    """FLIP_DST_TOUCH_FUTURE=1: with the phone's clock the network's and no run's record on the phone, the tracked files
    whose modification time is ahead of now get now (names only in the steps); nothing else is changed."""
    off = network_clock(host_clock(phone))
    if off:
        raise j.JourneyError(f"not started: {off}: now on the phone is not known to be the real time")
    done = json.loads(phone.ssh(f"python3 - future {RECORD} /", stdin=RESTORE, timeout=60))
    if done.get("refused"):
        raise j.JourneyError(f"not started: a run's record is on the phone ({RECORD}): put it back first with "
                             "FLIP_DST_RESTORE=1 journey.py dst_change")
    phone.steps.append("modification times ahead of now set to now: " + (", ".join(done["touched"]) or "none"))
    if done["ahead"]:
        raise j.JourneyError("still ahead of now: " + ", ".join(done["ahead"]))


def run(phone):
    if os.environ.get("FLIP_DST_RESTORE"):
        return restore_left(phone)
    if os.environ.get("FLIP_DST_TOUCH_FUTURE"):
        return touch_future(phone)
    if not j.far_end_ready():
        raise j.JourneyError("not started: the far end is not running (tools/telephony/far-end/voice.py start)")
    number = isd.far_number()
    facts = json.loads(phone.ssh("python3 - /", stdin=FACTS))
    reason = refusal(facts, host_clock(phone))
    if reason:
        raise j.JourneyError(f"not started: {reason}")
    plan = choose(zone_of(facts["link"]), time.time())
    moments = [t for kind in ("spring", "fall") for t in (plan[kind][0] - 60, plan[kind][0] + 60)]
    wanted = [plan[kind][side] for kind in ("spring", "fall") for side in (1, 2)]
    if phone.ssh(f"python3 - {plan['zone']} " + " ".join(map(str, moments)), stdin=ZONECHECK).split() != list(map(str, wanted)):
        raise j.JourneyError("not started: the phone's tz database does not give this host's offsets around the changes")
    run_id = time.strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)
    record = {"run": run_id, "boot": facts["boot"], "offset": facts["offset"], "switches": facts["switches"],
              "stores": facts["stores"], "sounds": facts["sounds"], "link": facts["link"],
              "link_times": facts["link_times"], "timezone": facts["timezone"]}
    made = phone.ssh("python3 -c " + shlex.quote(MAKE_RECORD) + f" {RECORD}", stdin=json.dumps(record)).strip()
    if made != "MADE":
        raise j.JourneyError(f"not started: an earlier run's record is on the phone ({RECORD})")
    rtc_offset = facts["rtc"] - facts["realtime"] if facts.get("rtc") is not None else None
    place = f"{PLACES}-{run_id}"
    problem, own, notes = None, {}, []
    try:
        deadline = float(phone.ssh("python3 -c 'import time; print(time.clock_gettime(time.CLOCK_BOOTTIME))'")) + LIFE
        phone.ssh(f"mkdir -m 700 {place} && cat > {place}/watch.py", stdin=RESTORE)
        phone.ssh(f"setsid timeout -s KILL {LIFE + 300} python3 {place}/watch.py watch {RECORD} / {place} {deadline:.0f} "
                  "</dev/null >/dev/null 2>&1 &")
        phone.steps.append(f"the run's record is on the phone; its watchdog puts everything back by itself in {LIFE} s")
        with phone.silent():
            calls = body(phone, plan, facts, number, own, notes)
    except BaseException as failed:
        problem, calls = failed, None
    report, problems = restore(phone, place)
    problems += verify(phone, report, rtc_offset)
    if own:
        try:
            spc.remove_own(phone, own)
        except (j.JourneyError, subprocess.SubprocessError) as failed:
            problems.append(f"the run's texts could not be removed: {failed}")
    if calls and phone.ssh("flip-call-log list-ui 0 2>/dev/null | sha256sum").split()[0] != calls:
        problems.append("the call log is not byte for byte what it was before the run")
    phone.steps.extend(notes)
    phone.steps.append(f"put back: clock {report.get('clock', 'unknown')}, zone {report.get('zone', 'as it was')}, "
                       f"Clock stores {report.get('stores', '?')} (the interface restarted when one differed), "
                       f"network replay {report.get('replay', 'not needed')}, "
                       f"times put back {report.get('times', '?')}")
    if not problems:
        phone.ssh(f"rm -- {RECORD}")
        phone.steps.append("the clock is the network's time again (this host's, within 2 s), the RTC never moved, "
                           "every file as it was (bytes, mode, owner, modification time); the record is removed")
    if problem is not None:
        if problems and isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; and {'; '.join(problems)}") from problem
        if problems:
            print("  " + "; ".join(problems), file=sys.stderr)
        raise problem
    if problems:
        raise j.JourneyError("; ".join(problems) + f"; the record is kept ({RECORD})")
