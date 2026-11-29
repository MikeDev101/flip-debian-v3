#!/usr/bin/python3 -B
"""Each safety rule of the two lifecycle journeys broken in turn (a copy of the journeys with one change), and the
host tests run on that copy: every mutant must make them fail. Prints one line per mutant; exit 1 if any survives.

    python3 -B tools/acceptance/lifecycle-gaps/run_mutants.py"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
JOURNEYS = HERE.parents[0] / "phone-journey/journeys"
TESTS = HERE / "test_lifecycle_gaps.py"

# (journey, rule broken, text, replacement): the text occurs exactly once in the journey
MUTANTS = [
    ("interrupted_send", "inflight passes the submission on without stopping the sender",
     'return "hold" if mode == "before" else "forward-hold"', 'return "hold" if mode == "before" else "forward"'),
    ("interrupted_send", "before lets the submission reach the adapter",
     'return "hold" if mode == "before" else "forward-hold"', 'return "forward-hold"'),
    ("interrupted_send", "the relay never passes the held submission on",
     'link = upstream(line) if action == "forward-hold" else None', "link = None"),
    ("interrupted_send", "the sender is not tied to its relay (no PR_SET_PDEATHSIG)",
     "libc.prctl(1, signal.SIGKILL)", "pass"),
    ("interrupted_send", "the relay keeps a stopped sender past HOLD",
     "limit = min(end, time.monotonic() + hold)", "limit = end"),
    ("interrupted_send", "admission ignores a call", 'if facts.get("calls"):\n        return f"the phone is not idle',
     'if False:\n        return f"the phone is not idle'),
    ("interrupted_send", "admission ignores a row already Sending",
     'if facts.get("sending") or facts.get("mms_sending"):', 'if facts.get("mms_sending"):'),
    ("interrupted_send", "admission ignores a held modem lock", 'if lock != "free":', 'if lock not in ("free", "busy"):'),
    ("interrupted_send", "the lock probe never says busy", 'return "busy"', 'return "free"'),
    ("interrupted_send", "run() starts despite a refusal",
     '    if reason:\n        raise j.JourneyError(f"not started: {reason}")\n    run_id',
     '    if False:\n        raise j.JourneyError(f"not started: {reason}")\n    run_id'),
    ("interrupted_send", "a row that was there before the run is taken for the run's",
     "if identity in earlier or not", "if not"),
    ("interrupted_send", "rows are removed while a relay may still run", 'if own and stopped["all"]:', "if own:"),
    ("interrupted_send", "no cleanup after Ctrl-C", "    except BaseException as failed:\n        problem = failed",
     "    except j.JourneyError as failed:\n        problem = failed"),
    ("interrupted_send", "a never-submitted text that arrived is accepted",
     "if kind in NEVER_SUBMITTED and count:", "if False:"),
    ("interrupted_send", "a text that arrived twice is accepted", "if count > 1:", "if False:"),
    ("dst_change", "the switches and sound settings are not put back", "for path, was in files(kept)[len(STORES):]:",
     "for path, was in files(kept)[len(STORES):len(STORES) + 1]:"),
    ("dst_change", "the Clock stores are not put back",
     'changed = [name for name in STORES if not same(held(at("/etc/flip/" + name)), kept["stores"][name], times=False)]',
     "changed = []"),
    ("dst_change", "a store whose only difference is its time is rewritten and the interface restarted",
     'kept["stores"][name], times=False)]', 'kept["stores"][name])]'),
    ("dst_change", "the modification times are not put back", "            put_times(at(path), was)\n",
     "            pass\n"),
    ("dst_change", "the zone link's times are not put back",
     'os.utime(localtime, ns=tuple(reversed(kept["link_times"])), follow_symlinks=False)', "pass"),
    ("dst_change", "the comparison ignores the modification time",
     "return now[:3] == was[:3] and (not times or len(was) < 4 or now[3] == was[3])", "return now[:3] == was[:3]"),
    ("dst_change", "the sound settings are not in the record",
     '"stores": facts["stores"], "sounds": facts["sounds"], "link": facts["link"],',
     '"stores": facts["stores"], "link": facts["link"],'),
    ("dst_change", "the repair touches tracked files that are not ahead of now", "if plain and st.st_mtime_ns > now:",
     "if plain:"),
    ("dst_change", "the repair runs beside a run's record", 'if os.path.lexists(record):\n        return {"refused"',
     'if False:\n        return {"refused"'),
    ("dst_change", "the repair trusts a phone clock that is not the network's",
     'raise j.JourneyError(f"not started: {off}: now on the phone', 'print(f"not started: {off}: now on the phone'),
    ("dst_change", "the alarm timer is looked for on the plain wall clock too (the first phone run's failure)",
     'alarm = [t for t in reading["timers"] if t["clock"] == CLOCK_REALTIME_ALARM]',
     'alarm = [t for t in reading["timers"] if t["clock"] in (CLOCK_REALTIME_ALARM, CLOCK_REALTIME)]'),
    ("dst_change", "one of two indistinguishable timers is picked", "    if len(timers) != 1:\n",
     "    if not timers:\n"),
    ("dst_change", "the plain-clock fallback takes the clock-change watch for the alarm",
     '    if not alarm:\n        raise j.JourneyError("the interface has no CLOCK_REALTIME_ALARM',
     '    alarm = alarm or [t for t in reading["timers"] if t["clock"] == CLOCK_REALTIME][:1]\n'
     '    if not alarm:\n        raise j.JourneyError("the interface has no CLOCK_REALTIME_ALARM'),
    ("dst_change", "a timer armed otherwise than the interface arms it is accepted",
     'if timers[0]["flags"] != flags:', "if False:"),
    ("dst_change", "the timerfds are not in the evidence",
     "phone.steps.append(f\"the interface's timerfds: {timer_text(reading['timers'])}\")", "pass"),
    ("dst_change", "the clock is put back from the wall clock, not the boot clock",
     'target = boottime + kept["offset"]', "target = realtime"),
    ("dst_change", "the clock is set after a restart too (the boot clock of another boot)",
     'if boot == kept["boot"]:', "if True:"),
    ("dst_change", "the watchdog does not wait for its deadline", "if clocks()[1] >= deadline:", "if True:"),
    ("dst_change", "the watchdog ignores the host's done", 'while not os.path.exists(os.path.join(place, "done")):',
     "while True:"),
    ("dst_change", "the network replay runs although Automatic date & time was off",
     'if switch is None or base64.b64decode(switch[1]).strip() != b"0":', "if True:"),
    ("dst_change", "no restore after Ctrl-C", "    except BaseException as failed:\n        problem, calls = failed, None",
     "    except j.JourneyError as failed:\n        problem, calls = failed, None"),
    ("dst_change", "the record is removed though something was not put back",
     '    if not problems:\n        phone.ssh(f"rm -- {RECORD}")', '    if True:\n        phone.ssh(f"rm -- {RECORD}")'),
    ("dst_change", "the record is not exclusive",
     "os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)",
     "os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)"),
    ("dst_change", "admission ignores an earlier run's record", 'if facts.get("record"):', "if False:"),
    ("dst_change", "admission ignores the owner's alarms", 'if facts.get("alarms") != 0:', 'if facts.get("alarms") is None:'),
    ("dst_change", "admission ignores a phone clock that is not the network's",
     'if host.get("offset") is None or abs(host["offset"]) > 2 + host.get("uncertainty", 0):',
     'if host.get("offset") is None:'),
    ("dst_change", "admission ignores a host clock without NTP", 'if host.get("ntp") != "yes":', "if False:"),
    ("dst_change", "a wall time that occurs twice is taken as the earlier instant",
     "return max(valid) if valid else", "return min(valid) if valid else"),
    ("dst_change", "the fall-back is taken as a second spring-forward",
     "fall = next((t for t in found if t[2] < t[1]), None)", "fall = next((t for t in found if t[2] > t[1]), None)"),
    ("dst_change", "the timer is looked for on the monotonic clock too",
     't["clock"] in (CLOCK_BOOTTIME_ALARM, CLOCK_BOOTTIME)]', 't["clock"] in (1, CLOCK_BOOTTIME_ALARM, CLOCK_BOOTTIME)]'),
]


def main():
    survived = 0
    for number, (name, rule, text, replacement) in enumerate(MUTANTS, 1):
        with tempfile.TemporaryDirectory(prefix="lifecycle-mutant-") as tmp:
            for journey in ("interrupted_send", "dst_change"):
                shutil.copy(JOURNEYS / f"{journey}.py", Path(tmp) / f"{journey}.py")
            target = Path(tmp) / f"{name}.py"
            source = target.read_text()
            if source.count(text) != 1:
                print(f"BAD   {number:2} {name}: {rule} (its text occurs {source.count(text)} times)")
                survived += 1
                continue
            target.write_text(source.replace(text, replacement))
            done = subprocess.run([sys.executable, "-B", str(TESTS)], capture_output=True, text=True, timeout=900,
                                  env=dict(os.environ, LIFECYCLE_JOURNEYS=tmp), cwd=tmp)
            killed = done.returncode != 0
            survived += not killed
            print(f"{'KILLED' if killed else 'SURVIVED'} {number:2} {name}: {rule}")
    print(f"{len(MUTANTS) - survived} of {len(MUTANTS)} mutants killed")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
