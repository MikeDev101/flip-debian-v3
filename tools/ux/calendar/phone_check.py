#!/usr/bin/env python3
"""Explicit handset proof of the Calendar backend on private persistent files as flip-ui.

This runs native C fixtures through tools/flip run; it never opens the person's
Calendar, starts the GUI, rings, or touches the modem. All fixture files are
removed by the native checks and the tracked flip-run cleanup trap.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
from fixture_build import FIXTURES, build_fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="explicitly run on the USB-connected phone")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.run:
        parser.error("--run is required; no handset operation was started")
    sources = {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
               for name in ("cal_rules.c", "cal_ics.c", "cal_store.c", "cal_rules.h", "cal_store.h", "test_tmpdir.h", "fixture_build.py", "run-phone-fixtures.sh", "../../platform/atomic-file/flip_write_file.h", *FIXTURES)}
    with tempfile.TemporaryDirectory(prefix="calendar-phone-") as directory:
        binaries = []
        for fixture in FIXTURES:
            binary = Path(directory) / fixture[:-2]
            build_fixture("arm-linux-gnueabihf-gcc", binary, fixture)
            binaries.append(binary)
        started = time.monotonic()
        run = subprocess.run([str(ROOT / "tools/flip"), "run", *map(str, binaries),
                              str(HERE / "run-phone-fixtures.sh"), "--", "sh ./run-phone-fixtures.sh"],
                             capture_output=True, text=True, timeout=180)
        output = run.stdout + run.stderr
        checks = [int(n) for n in re.findall(r"^([1-9][0-9]*) (?:fault )?checks PASS$", output, re.M)]
        passed = run.returncode == 0 and len(checks) == 2 and "fixture uid=10100\n" in output and "fixture filesystem=ext4\n" in output and "private persistent fixture directory empty" in output
        report = {"date": time.strftime("%Y-%m-%d"), "result": "PASS" if passed else "FAIL",
                  "elapsed_s": round(time.monotonic() - started, 3), "uid": 10100,
                  "files": "disposable /var/tmp/flip-run directory, private persistent filesystem",
                  "filesystem": "ext4" if "fixture filesystem=ext4\n" in output else "unproven",
                  "checks": checks, "sources_sha256": sources,
                  "limits": "Native backend only. Syscall failures are injected inside the fixture; no actual power cut, GUI, reminder wake, sound or generic importer is proven."}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(output, end="")
        print(report["result"], "Calendar native handset fixtures")
        return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
