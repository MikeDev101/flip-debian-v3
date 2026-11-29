"""Switched off, the phone tells the network at once (the non-physical substitute for a truly-off
phone): switched off with the cable in, a far-end call placed AHEAD seconds later must be answered by the network
(voicemail) or refused within FAST seconds, as when airplane mode was turned on that long before (2.3 s, 2026-11-25).
How the network treats a phone that left earlier is its own: a minute or more after leaving, by airplane mode or by
switching off alike, its calls reached voicemail only after 25-27 s (measured 2026-11-25), so the call is placed early.
The far end hangs up 1 s after it connects (its shortest hold). The phone then comes back in charging mode with no
radio, the power key starts the normal system again, committed, and the call log is as it was (the phone was off: no
row). Silent; needs the cable and tools/telephony/far-end; its number is never printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import re
import subprocess
import time

import journey as j

FAST = 15
AHEAD = 8


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if phone.ssh("cat /sys/class/power_supply/charger/online").strip() != "1":
        raise j.JourneyError("no charger online: this journey needs the USB cable in")
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on the main root")
    calls = phone.call_log()
    if phone.ssh("cat /etc/flip/ringer_mode 2>/dev/null; true").strip() != "0":
        raise j.JourneyError("the phone is not Silent: the far end calls it while it is off without reading it again")
    boot = phone.boot_id()
    phone.ssh("nohup /sbin/poweroff >/dev/null 2>&1 </dev/null &")
    phone.steps.append("switched off with the cable in")
    try:
        time.sleep(AHEAD)
        far = subprocess.run([sys.executable, str(j.VOICE), "call", "--ring", "45", "--hold", "1", "--handset-off"],
                             capture_output=True, text=True, timeout=180)
        try:
            report = json.loads(far.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            lines = [l for l in far.stderr.splitlines() + far.stdout.splitlines() if l.strip()]
            said = re.sub(r"\d{4,}", "#", lines[-1])[:160] if lines else ""     # digits masked: never a number
            raise j.JourneyError("the far end gave no report" + (f" ({said})" if said else ""))
        events = dict((name, at) for name, at in report.get("events", []))
        if "connected" in events:
            at, how = events["connected"], "answered by the network (voicemail)"
        elif "call screen gone before an answer" in events:
            at, how = events["call screen gone before an answer"], "refused by the network"
        else:
            raise j.JourneyError(f"the far end's call rang {report.get('result')!r} for the whole 45 s: the network still "
                                 "thought the phone was there")
        if at > FAST:
            raise j.JourneyError(f"the call was {how} only after {at} s (over {FAST} s): it rang into nothing first")
        phone.steps.append(f"a far-end call {AHEAD} s after switching off was {how} after {at} s (at most {FAST})")
        boot = phone.come_back(boot, "in charging mode")
        mode = phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip()
        if mode not in ("8", "9"):
            raise j.JourneyError(f"after power-off: boot mode {mode!r}, not charging mode")
        if phone.ssh("pgrep -x flip-rild >/dev/null && echo radio; true").strip():
            raise j.JourneyError("the radio runs in charging mode")
        phone.steps.append(f"charging mode (boot mode {mode}), no radio")
    finally:
        if phone.boot_id() and phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip() in ("8", "9"):
            before = phone.boot_id()
            # the power key held: flip-charger restarts the phone after 2 s (as journey power_off_charging does)
            subprocess.run([sys.executable, str(j.TOOLS / "key-send.py"), "116", "1"], check=True, capture_output=True)
            phone.come_back(before, "after the power key")
    if phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip() != "0":
        raise j.JourneyError("not back in the normal system")
    phone.steps.append("the power key started the normal system again, committed")
    if phone.call_log() != calls:
        raise j.JourneyError("the call log changed: the phone was off, it should hold no row of that call")
    phone.steps.append("the call log is as it was")
