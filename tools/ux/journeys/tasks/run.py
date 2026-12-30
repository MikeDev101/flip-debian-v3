#!/usr/bin/env python3
"""Run host task journeys across Messages, Contacts and Settings.

    python3 -I -B tools/ux/journeys/tasks/run.py --binary PATH [--app NAME] [--jobs N]
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common
import contacts
import messages
import settings

MODULES = {module.APP: module for module in (messages, contacts, settings)}
MAX_JOBS = 12


def execute(bench, journey):
    status, raw_states, jobs = common.run_journey(None, journey.steps, bench=bench, backlight=journey.backlight)
    if status != "ok":
        reason = "interface %s" % status
        ok = False
    elif not raw_states:
        reason = "interface produced no state dump"
        ok = False
    else:
        try:
            states = common.settled(raw_states, len(journey.steps))
            reason = journey.verify(states, jobs)
            ok = True
        except AssertionError as error:
            reason = str(error)
            ok = False
    if journey.expected_fail:
        if not ok:
            return "EXPECTED-FAIL", "%s (%s)" % (journey.expected_fail, reason), False
        return "FAIL", "expected failure did not occur: %s" % journey.expected_fail, False
    return ("PASS" if ok else "FAIL"), reason, ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, help="path to built flip-ui binary")
    parser.add_argument("--app", action="append", help="app module to run (messages, contacts, settings)")
    parser.add_argument("--jobs", type=int, default=min(MAX_JOBS, max(1, (os.cpu_count() or 2) - 4)))
    options = parser.parse_args()
    if not shutil.which("qemu-arm") or not shutil.which("bwrap") or not Path(options.binary).is_file():
        print("qemu-arm, bwrap and a built interface binary are needed", file=sys.stderr)
        return 2
    selected = options.app or list(MODULES)
    unknown = [name for name in selected if name not in MODULES]
    if unknown:
        print("unknown app: %s (choose from %s)" % (", ".join(unknown), ", ".join(MODULES)), file=sys.stderr)
        return 2
    journeys = [journey for name in selected for journey in MODULES[name].JOURNEYS]
    workers = max(1, min(MAX_JOBS, options.jobs, len(journeys)))
    bench = common.Bench(options.binary)
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda item: execute(bench, item), journeys))
    failed = 0
    for journey, (verdict, reason, ok) in zip(journeys, results):
        print("%s %s/%s: %s" % (verdict, journey.app, journey.name, reason))
        if not ok:
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as error:
        print("could not run: %s" % error, file=sys.stderr)
        sys.exit(2)
