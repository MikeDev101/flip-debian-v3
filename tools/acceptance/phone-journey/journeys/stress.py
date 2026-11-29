"""Calls and texts in a row (CALLS missed calls and TEXTS texts from the far end, default 20
and 40; FLIP_STRESS_CALLS / FLIP_STRESS_TEXTS change them). Before and after: the resident memory and open descriptors
of the daemons that handle them (the GUI, the RIL, the audio daemon, the service manager, flip-hookd), the stores'
SQLite integrity, LTE+IMS registration. Passes when every call and text arrived in its store, the stores are intact,
the radio is still registered, and no daemon grew by more than MEMORY_SLACK_KB of memory or DESCRIPTOR_SLACK
descriptors (a leak per event would show many times that). The phone is silent; the far-end line's conversation and
the test calls are deleted through the UI at the end, whatever happened. A text the far end does not deliver is
counted, not failed (Voice slows a line that sends many): what must hold is that every text the radio bridge stored
is in the store (none lost on the phone), and at least three quarters arrived. Needs tools/telephony/far-end; its
number is never printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import os
import time

import journey as j

DAEMONS = ("flip-ui", "flip-rild", "flip-audiod", "android-shim", "flip-hookd")   # process names (the RIL names itself flip-rild)
MEMORY_SLACK_KB = 2048
DESCRIPTOR_SLACK = 8
STORES = ("/var/lib/flip/messages.sqlite", "/var/lib/flip/calls.sqlite")


def usage(phone):
    """{daemon: (resident KiB, open descriptors)} for the running ones (the oldest process of the name: the daemon,
    not one of flip-hookd's short-lived request handlers)."""
    out = phone.ssh("for n in " + " ".join(DAEMONS) + "; do p=$(pgrep -o -x $n) || continue; "
                    "echo $n $(awk '/^VmRSS:/{print $2}' /proc/$p/status) $(ls /proc/$p/fd | wc -l); done")
    return {name: (int(rss), int(fds)) for name, rss, fds in (line.split() for line in out.splitlines() if line.count(" ") == 2)}


def intact(phone):
    out = phone.ssh("for f in " + " ".join(STORES) + "; do [ -f $f ] && python3 -c 'import sqlite3, sys; "
                    "print(sqlite3.connect(\"file:\" + sys.argv[1] + \"?mode=ro\", uri=True).execute(\"PRAGMA integrity_check\")"
                    ".fetchone()[0])' $f; done")
    return all(line == "ok" for line in out.split()) and out.strip() != ""


def registered(phone):
    return phone.ssh("cat /run/flip-modem.sock.status 2>/dev/null; true").split()[2:3] in (["1"], ["5"])


def delivered(phone, since):
    """(text PDUs the radio bridge stored, text messages in the store) since SINCE: equal when the phone lost none
    (the test's texts are one part each; a long text from someone else during the test would count twice)."""
    out = phone.ssh("python3 -c 'import sqlite3, sys; d = sqlite3.connect(\"file:/var/lib/flip/messages.sqlite?mode=ro\", "
                    "uri=True); s = float(sys.argv[1]); print(d.execute(\"SELECT count(*) FROM raw_pdus WHERE received >= ? AND "
                    "kind = ?\", (s, \"message\")).fetchone()[0], d.execute(\"SELECT count(*) FROM messages WHERE created >= ? AND "
                    "kind = ? AND direction = ?\", (s, \"message\", \"incoming\")).fetchone()[0])' " + str(since))
    pdus, stored = out.split()
    return int(pdus), int(stored)


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    calls_wanted = int(os.environ.get("FLIP_STRESS_CALLS", "20"))
    texts_wanted = int(os.environ.get("FLIP_STRESS_TEXTS", "40"))
    if not intact(phone) or not registered(phone):
        raise j.JourneyError("the stores or the registration are not right before the test")
    before_usage = usage(phone)
    calls_before = phone.call_log()
    since = float(phone.ssh("date +%s"))
    phone.steps.append("before: " + ", ".join(f"{n} {kb} KiB {fd} fds" for n, (kb, fd) in sorted(before_usage.items())))
    started = time.monotonic()
    missing = 0
    with phone.silent():
        try:
            for n in range(max(calls_wanted, texts_wanted)):
                if n < texts_wanted:
                    try:
                        phone.far_end_text("stress")
                    except j.JourneyError:
                        missing += 1                 # the far end's text did not come (counted against the radio below)
                if n < calls_wanted:
                    phone.missed_call()
            pdus, stored = delivered(phone, since)
            phone.steps.append(f"{calls_wanted} calls and {texts_wanted - missing} of {texts_wanted} texts arrived in "
                               f"{time.monotonic() - started:.0f} s; the radio bridge stored {pdus} texts, the store holds "
                               f"{stored} (the far end did not deliver {missing})")
            if stored != pdus:
                raise j.JourneyError(f"the radio received {pdus} texts and the store holds {stored}: the phone lost some")
            if missing > texts_wanted // 4:
                raise j.JourneyError(f"only {texts_wanted - missing} of {texts_wanted} texts reached the phone: too few to judge")
            after_usage = usage(phone)
            phone.steps.append("after: " + ", ".join(f"{n} {kb} KiB {fd} fds" for n, (kb, fd) in sorted(after_usage.items())))
            grown = [f"{n} +{after_usage[n][0] - kb} KiB +{after_usage[n][1] - fd} fds" for n, (kb, fd) in before_usage.items()
                     if n in after_usage and (after_usage[n][0] - kb > MEMORY_SLACK_KB or after_usage[n][1] - fd > DESCRIPTOR_SLACK)]
            if not intact(phone):
                raise j.JourneyError("a store fails SQLite's integrity check after the stress")
            if not registered(phone):
                raise j.JourneyError("the radio is not registered after the stress")
            phone.steps.append("the stores pass their integrity check; the radio is registered")
            if grown:
                raise j.JourneyError("grew beyond the allowance: " + "; ".join(grown))
            phone.steps.append(f"no daemon grew by more than {MEMORY_SLACK_KB} KiB or {DESCRIPTOR_SLACK} descriptors")
        finally:
            remove(phone, calls_before)
    phone.home()


def remove(phone, calls_before):
    """The test data goes, through the UI, whatever happened: the far-end line's conversation, then its calls (one row:
    Call history groups them)."""
    phone.home()
    listed = phone.conversations()
    text = next((f for f in (listed[0] if listed else []) if f.startswith("stress ")), None)
    if text:
        phone.messages_select(text)
        phone.delete_ticked(1, "Delete conversations?", "1 conversation")
    made = [row for row in phone.call_log() if row not in calls_before]
    if made:
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", f"{len(made)} calls" if len(made) > 1 else "1 call")
    if phone.call_log() != calls_before:
        raise j.JourneyError("after Delete the call log is not what it was before the stress")
    phone.steps.append("the test conversation and calls are deleted; the call log is as it was")
