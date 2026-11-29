#!/usr/bin/python3 -B
"""Mutation pass: each mutation breaks one rule in a private copy, and the tests must fail for every one of them and
pass on the unmutated copy (the control).
  rules:  alarm_rules.c                                    <- test_alarm_rules.c
  audio:  build/tools/flip-audiod.c                        <- test_alarm_audio.py (CLOCK_AUDIOD=<mutated copy>)
  interface: build/gui/clock.c                             <- journeys.py, the journeys each mutation must break
             (CLOCK_TREE=<tree>, default this repository, its interface built; rebuilt for each mutation)

    python3 -I -B tools/ux/clock-alarm/run_mutations.py [rules|audio|interface]   exit status = mutations not caught (+1 per failed control)
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
MUTATIONS = [
    ("a repeated wall time resolves to the earlier instant", "candidate > valid) valid = candidate", "(valid == -1 || candidate < valid)) valid = candidate"),
    ("a wall time in a DST gap moves back instead of on", "if (candidate > any) any = candidate;", "if (any == -1 || candidate < any) any = candidate;"),
    ("an alarm at exactly now is today, not tomorrow", "if (alarm_resolve(&w) <= now) w = add_days(w, 1);", "if (alarm_resolve(&w) < now) w = add_days(w, 1);"),
    ("repeat days ignored", "for (int i = 0; i < 7 && repeats(a)", "for (int i = 0; i < 0 && repeats(a)"),
    ("weekday off by one", "\treturn t.tm_wday;", "\treturn (t.tm_wday + 1) % 7;"),
    ("clock set back: the previous repeat day is not checked", "if ((prior(a, date, &before) && now < alarm_resolve(&before))", "if ((false && prior(a, date, &before))"),
    ("missed-alarm lifetime doubled", "now > at + ALARM_MISSED_TTL) {", "now > at + 2 * ALARM_MISSED_TTL) {"),
    ("re-registered alarm rings 20 s late, not 15", "if (now < at + ALARM_FIRE_BUFFER)", "if (now < at + ALARM_FIRE_BUFFER + 5)"),
    ("snooze keeps the seconds", "until - until % 60", "until"),
    ("a stopped repeating alarm can get the same instance again", "if (rang && ended >= 0", "if (false && ended >= 0"),
    ("a single alarm stays on after it rang", "if (!repeats(a)) { a->enabled = false; a->state = ALARM_IDLE; return; }", "if (!repeats(a)) { a->state = ALARM_IDLE; return; }"),
    ("auto-silence one second late", "if (now >= at + (time_t)silence * 60) { miss(a, now); return ALARM_MISS; }", "if (now > at + (time_t)silence * 60) { miss(a, now); return ALARM_MISS; }"),
    ("never auto-silenced", "if (now >= at + (time_t)silence * 60) { miss(a, now); return ALARM_MISS; }", "if (false) { miss(a, now); return ALARM_MISS; }"),
    ("restart: a ringing alarm keeps ringing past its silence time", "if (a->state == ALARM_FIRING && now < at + (time_t)silence * 60) return ALARM_FIRE;", "if (a->state == ALARM_FIRING) return ALARM_FIRE;"),
    ("a new alarm does not end the one already ringing", "if (started >= 0 && previous >= 0 && set->items[previous].state == ALARM_FIRING) {", "if (false) {"),
    ("of two alarms due together, the first keeps ringing", "if (started >= 0) { miss(&set->items[started], now); result.missed++; }\n\t\t\tstarted = (int)i;", "if (started < 0) started = (int)i; else { miss(a, now); result.missed++; }"),
    ("a snooze moves with the time zone", "return a->state == ALARM_SET ? alarm_resolve(&a->at) : a->state == ALARM_IDLE ? -1 : a->instant;", "return a->state == ALARM_IDLE ? -1 : alarm_resolve(&a->at);"),
    ("store: enabled without an instance accepted", "if (a->enabled != (a->state != ALARM_IDLE)) return false;", ""),
    ("store: duplicate id accepted", "if (ok && (alarm_find(set, a.id) || set->count >= ALARM_MAX)) ok = false;", "if (ok && set->count >= ALARM_MAX) ok = false;"),
    ("store: an unterminated last line accepted", "bool ok = end && length < sizeof line;", "bool ok = length < sizeof line;"),
    ("store: tabs in a label not cleaned", "if (*p < 0x20 || *p == 0x7f) *p = ' ';", "if (*p == '\\n') *p = ' ';"),
    ("upcoming window three hours", "return at > now && at - now <= ALARM_UPCOMING;", "return at > now && at - now <= ALARM_UPCOMING + 3600;"),
    ("missed alarm shown past 12 hours", "return at >= 0 && now <= at + ALARM_MISSED_TTL;", "return at >= 0 && now <= at + ALARM_MISSED_TTL + 60;"),
    ("toast without the serial comma", "\"Alarm set for %s, %s, and %s from now\"", "\"Alarm set for %s, %s and %s from now\""),
    ("toast rounds minutes up", "minutes = delta / 60 % 60", "minutes = (delta + 59) / 60 % 60"),
    ("week shown from Monday", "{\"Sun\", \"Mon\", \"Tue\", \"Wed\", \"Thu\", \"Fri\", \"Sat\"}", "{\"Mon\", \"Tue\", \"Wed\", \"Thu\", \"Fri\", \"Sat\", \"Sun\"}"),
]


AUDIO_MUTATIONS = [
    ("the alarm stops for the call-silenced marker", "if (ring && ring_silenced())", "if ((ring || alarm) && ring_silenced())"),
    ("the alarm sounds in quiet-test mode", "if ((ring || alarm) && quiet_mode)", "if (ring && quiet_mode)"),
    ("the alarm sounds at volume 0", "if ((ring || alarm) && !__atomic_load_n(&volume", "if (ring && !__atomic_load_n(&volume"),
    ("a ring cannot end an alarm", "if (alarming && !ring) { reply(fd, \"ERROR alarm\\n\"); return 0; }", "if (alarming) { reply(fd, \"ERROR alarm\\n\"); return 0; }"),
    ("later sounds cut the alarm", "if (alarming && !ring) { reply(fd, \"ERROR alarm\\n\"); return 0; }", ""),
    ("a second alarm restarts the first", "if (alarm && alarming) { reply(fd, \"OK\\n\"); return 0; }", ""),
    ("alarm-stop does nothing", "stop_alarm ? PLAYBACK_ALARM", "stop_alarm ? PLAYBACK_RING"),
    ("a route change ends the alarm", "if (!ringing && !alerting && !alarming) stop_playback();", "if (!ringing && !alerting) stop_playback();"),
    ("the alarm ends at the ring's bound", "p->limit_ms = alarm ? alarm_limit_ms() : 0;", "p->limit_ms = 0;"),
    ("the alarm does not loop", "p->ring = ring || alarm;", "p->ring = ring;"),
    ("the alarm plays on the media route", "else if (ring || alarm || alert || notify) p->device = 2;", "else if (ring || alert || notify) p->device = 2;"),
    ("the recorder may start over an alarm", "if (alarming) { reply(fd, \"ERROR alarm\\n\"); return 0; }\n        if (strlen(command + 7)", "if (strlen(command + 7)"),
]


def run_audio(source):
    result = subprocess.run([sys.executable, "-I", "-B", str(HERE / "test_alarm_audio.py")], capture_output=True, text=True,
                            timeout=900, env=dict(os.environ, CLOCK_AUDIOD=str(source)))
    return "pass" if result.returncode == 0 else "fail"


def audio():
    missed = 0
    with tempfile.TemporaryDirectory(prefix="alarm-mut-audio-") as work:
        tree = Path(work)
        subprocess.run(["git", "-C", str(HERE.parents[2]), "archive", "HEAD", "build/tools/flip-audiod.c", "build/tools/flip-device-state.h",
                        "tools/platform/settings/flip_read_setting.h", "build/rootfs-overlay/usr/local/sbin/flip-audio-native"],
                       stdout=open(tree / "head.tar", "wb"), check=True)
        subprocess.run(["tar", "-xf", "head.tar"], cwd=tree, check=True)
        source = tree / "build/tools/flip-audiod.c"
        original = source.read_text()
        control = run_audio(source)
        print(f"audio control (unmutated): {control}")
        for name, old, new in AUDIO_MUTATIONS:
            if original.count(old) != 1:
                print(f"NOT APPLIED  {name} (pattern found {original.count(old)} times)"); missed += 1; continue
            source.write_text(original.replace(old, new))
            outcome = run_audio(source)
            missed += outcome == "pass"
            print(f"{'caught' if outcome != 'pass' else 'MISSED'}  {name}: {outcome}")
        source.write_text(original)
    print(f"audio: {len(AUDIO_MUTATIONS) - missed} of {len(AUDIO_MUTATIONS)} mutations caught")
    return missed + (control != "pass")


INTERFACE_MUTATIONS = [
    ("closing the lid does not stop a ringing alarm", "void clock_lid_changed(bool closed) { if (ringing && closed) act(RING_STOP); }",
     "void clock_lid_changed(bool closed) { (void)closed; }", ["lid-closed-volume-silences-lid-stops"]),
    ("a call does not snooze a ringing alarm", "if (started && ringing) act(RING_SNOOZE);", "(void)started;", ["call-snoozes"]),
    ("no sound after the call that kept it silent", "if (ended && ringing && !silenced) { sound_tries = 0; sound_start(); }", "(void)ended;",
     ["alarm-during-call"]),
    ("an alarm due during an incoming call rings", "if (call_incoming()) {", "if (false) {", ["incoming-call-snoozes-new-alarm"]),
    ("Back does not stop", "if (code == K_BACK) { act(RING_STOP); return true; }", "if (code == K_BACK) return true;", ["back-key-stops"]),
    ("End (all pages closed) does not stop", "if (ringing && plat_exit_code < 0) act(RING_STOP);", "(void)0;", ["end-key-stops"]),
    ("OK does not snooze", "if (code == K_OK) { act(RING_SNOOZE); return true; }", "if (code == K_OK) return true;", ["ring-snooze-ring-stop"]),
    ("volume keys ignored", "\tif (!ringing) return false;\n\tint keys", "\treturn false;\n\tint keys", ["lid-closed-volume-silences-lid-stops"]),
    ("the Volume buttons setting is ignored", "if (keys == 1) act(RING_SNOOZE); else if (keys == 2) act(RING_STOP); else silence();", "silence(); (void)keys;",
     ["volume-snoozes", "volume-stops"]),
    ("no wake lock while ringing", "plat_keep_awake(ringing && !silenced);", "plat_keep_awake(false);", ["ring-snooze-ring-stop"]),
    ("no vibration", "if (a->vibrate) { buzz = lv_timer_create(buzz_step, 1000, NULL); plat_vibrate(500); }", "(void)buzz_step;", ["ring-snooze-ring-stop"]),
    ("Silence leaves the sound on", "\tsilenced = true;\n\tsound_stop();", "\tsilenced = true;", ["silence-softkey"]),
    ("silence time setting ignored", "static int silence_minutes(void) { return choice(\"alarm_silence\", SILENCES, 6, 10); }",
     "static int silence_minutes(void) { (void)SILENCES; return 10; }", ["auto-silence-missed"]),
    ("missed alarms not listed in Notifications", "\t\tif (!alarm_missed_shown(a, now())) continue;", "\t\tcontinue;", ["auto-silence-missed", "missed-while-off"]),
    ("an edit not saved", "\tif (save()) return true;\n\talarms = *before;\n\treturn false;", "\t(void)before; return true;", ["edit", "create"]),
    ("a time-zone change not followed", "\tplat_watch_time_zone(zone_changed);", "\t(void)zone_changed;", ["zone-change"]),
    ("an unreadable store treated as empty (and later overwritten)", "if (skipped < 0) { alarms.count = 0; unavailable = true;", "if (skipped < 0) { alarms.count = 0;",
     ["store-unavailable"]),
    ("start-up does not look for alarms missed while off", "\tupdate(true);                                        /* start-up", "\tarm();                                        /* start-up", ["missed-while-off", "restart-while-ringing"]),
    ("the list does not offer Dismiss ahead", "if (alarm_dismissable(a, now())) items[n++]", "if (false) items[n++]", ["dismiss-upcoming"]),
]


def interface():
    tree = Path(os.environ.get("CLOCK_TREE") or HERE.parents[2])
    if not (tree / "build/gui/obj/liblvgl.a").exists():
        print("interface: CLOCK_TREE must name a tree whose interface is built (build/gui/obj/liblvgl.a)"); return 1
    missed = 0
    with tempfile.TemporaryDirectory(prefix="alarm-mut-ui-") as work:
        copy = Path(work)
        gui = copy / "build/gui"; (gui / "obj").mkdir(parents=True)
        source_gui = tree / "build/gui"
        for item in source_gui.iterdir():
            if item.suffix in (".c", ".h") or item.name == "Makefile":
                shutil.copy2(item, gui / item.name)
        (gui / "lvgl").symlink_to(source_gui / "lvgl")
        shutil.copytree(source_gui / "obj/lvgl", gui / "obj/lvgl", copy_function=shutil.copy2)
        shutil.copy2(source_gui / "obj/liblvgl.a", gui / "obj/liblvgl.a")
        for name in ("input", "tools", "rootfs-overlay"):
            (copy / "build" / name).symlink_to(tree / "build" / name)
        (copy / "tools").symlink_to(tree / "tools")
        original = (gui / "clock.c").read_text()
        def build_and_run(text, only):
            (gui / "clock.c").write_text(text)
            built = subprocess.run(["make", "-s", "-j8"], cwd=gui, capture_output=True, text=True)
            if built.returncode:
                return "build failed"
            command = [sys.executable, "-I", "-B", str(HERE / "journeys.py"), "--binary", str(gui / "flip-ui"), "--jobs", os.environ.get("CLOCK_JOBS", "6")]
            for name in only:
                command += ["--only", name]
            return "pass" if subprocess.run(command, capture_output=True, timeout=900).returncode == 0 else "fail"
        targets = sorted({name for *_, only in INTERFACE_MUTATIONS for name in only})
        control = build_and_run(original, targets)
        print(f"interface control (unmutated, {len(targets)} journeys): {control}")
        for name, old, new, only in INTERFACE_MUTATIONS:
            if original.count(old) != 1:
                print(f"NOT APPLIED  {name} (pattern found {original.count(old)} times)"); missed += 1; continue
            outcome = build_and_run(original.replace(old, new), only)
            missed += outcome == "pass"
            print(f"{'caught' if outcome == 'fail' else 'MISSED'}  {name}: {outcome}")
    print(f"interface: {len(INTERFACE_MUTATIONS) - missed} of {len(INTERFACE_MUTATIONS)} mutations caught")
    return missed + (control != "pass")


def run(source, work):
    binary = Path(work) / "t"
    build = subprocess.run(["cc", "-std=gnu11", "-O1", "-Wall", "-Wextra", "-o", str(binary), str(HERE / "test_alarm_rules.c"),
                            str(source), "-I", str(HERE)], capture_output=True, text=True)
    if build.returncode:
        return "build failed: " + build.stderr.strip().splitlines()[-1] if build.stderr.strip() else "build failed"
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
    return "pass" if result.returncode == 0 else "fail"


def rules():
    original = (HERE / "alarm_rules.c").read_text()
    missed = 0
    with tempfile.TemporaryDirectory(prefix="alarm-mut-") as work:
        source = Path(work) / "alarm_rules.c"
        source.write_text(original)
        control = run(source, work)
        print(f"control (unmutated): {control}")
        for name, old, new in MUTATIONS:
            if original.count(old) != 1:
                print(f"NOT APPLIED  {name} (pattern found {original.count(old)} times)"); missed += 1; continue
            source.write_text(original.replace(old, new))
            outcome = run(source, work)
            caught = outcome != "pass"
            missed += not caught
            print(f"{'caught' if caught else 'MISSED'}  {name}: {outcome}")
    print(f"rules: {len(MUTATIONS) - missed} of {len(MUTATIONS)} mutations caught")
    return missed + (control != "pass")


if __name__ == "__main__":
    parts = sys.argv[1:] or ["rules", "audio"]
    sys.exit(sum({"rules": rules, "audio": audio, "interface": interface}[part]() for part in parts))
