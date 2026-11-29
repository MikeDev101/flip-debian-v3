#!/usr/bin/python3 -B
"""Synthetic alarm store for the Clock previews and journeys (no real data).

    clock_fixture.py DIRECTORY NOW_LOCAL [--missed] [--empty]

Writes DIRECTORY/alarms in the interface's store format (alarm_rules.h) for the zone in TZ, as the interface would
after enabling the alarms at NOW_LOCAL ("2026-11-18 06:20"), and prints the epoch of NOW_LOCAL for
FLIPUI_ALARM_CLOCK. --missed adds a missed 05:45 alarm (Notifications row); --empty writes no alarms.
"""
import argparse
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import time

TONE = "/usr/share/flip/ringtones/1.wav"
MON_FRI, WEEKEND, EVERY_DAY = 0b0111110, 0b1000001, 0b1111111


def next_time(now, hour, minute, days):
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    while days and not days & 1 << ((candidate.weekday() + 1) % 7):      # bit 0 = Sunday
        candidate += timedelta(days=1)
    return candidate.strftime("%Y-%m-%d %H:%M")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory"); parser.add_argument("now")
    parser.add_argument("--missed", action="store_true"); parser.add_argument("--empty", action="store_true")
    args = parser.parse_args()
    time.tzset()
    now = datetime.strptime(args.now, "%Y-%m-%d %H:%M")
    rows = []
    if not args.empty:
        rows = [
            (1, 6, 30, MON_FRI, 1, 1, "Work"),
            (2, 7, 15, 0, 1, 1, ""),
            (3, 9, 0, WEEKEND, 0, 0, "Weekend run"),
            (4, 22, 0, EVERY_DAY, 1, 1, "Medicine"),
        ]
    lines = ["flip-alarms 1"]
    for id, hour, minute, days, enabled, vibrate, label in rows:
        at = next_time(now, hour, minute, days) if enabled else "-"
        lines.append("\t".join(map(str, (id, hour, minute, days, enabled, vibrate, 1 if enabled else 0, at, 0, "-", TONE, label))))
    if args.missed:
        missed = now.replace(hour=5, minute=45).strftime("%Y-%m-%d %H:%M")
        lines.append("\t".join(map(str, (5, 5, 45, 0, 0, 1, 0, "-", 0, missed, TONE, "Train"))))
    directory = Path(args.directory); directory.mkdir(parents=True, exist_ok=True)
    (directory / "alarms").write_text("\n".join(lines) + "\n")
    os.chmod(directory / "alarms", 0o600)
    print(int(time.mktime(now.timetuple())))


if __name__ == "__main__":
    sys.exit(main())
