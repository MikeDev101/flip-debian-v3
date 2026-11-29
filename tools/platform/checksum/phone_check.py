#!/usr/bin/env python3
"""Explicit handset proof of the shared CRC primitive, using synthetic vectors only."""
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
from test_crc32 import vector_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.run:
        parser.error("--run is required; no phone operation started")
    with tempfile.TemporaryDirectory(prefix="flip-crc32-phone-") as directory:
        work = Path(directory)
        inputs = {name: (HERE / name).read_bytes() for name in ("flip_crc32.h", "test_crc32.c", "test_crc32.py")}
        inputs["run-phone-fixtures.sh"] = (ROOT / "tools/ux/calendar/run-phone-fixtures.sh").read_bytes()
        for name, data in inputs.items():
            (work / name).write_bytes(data)
        count = vector_file(work / "vectors")
        inputs["vectors"] = (work / "vectors").read_bytes()
        binary = work / "crc32-tests"
        subprocess.run(["arm-linux-gnueabihf-gcc", "-std=c11", "-static", "-O2", "-Wall", "-Wextra", "-Werror",
                        str(work / "test_crc32.c"), "-o", str(binary)], check=True)
        inputs[binary.name] = binary.read_bytes()
        started = time.monotonic()
        result = subprocess.run([str(ROOT / "tools/flip"), "run", str(binary), str(work / "vectors"),
                                 str(work / "run-phone-fixtures.sh"), "--",
                                 "sh ./run-phone-fixtures.sh --program crc32-tests ./vectors"],
                                capture_output=True, text=True, timeout=120)
        output = result.stdout + result.stderr
        match = re.search(rf"^crc32: {count} independent vectors, ([1-9][0-9]*) checks, 0 failed$", output, re.M)
        passed = result.returncode == 0 and bool(match) and all(line in result.stdout.splitlines() for line in (
            "fixture filesystem=ext4", "fixture uid=10100", "private persistent fixture directory empty"))
        report = {"date": time.strftime("%Y-%m-%d"), "result": "PASS" if passed else "FAIL",
                  "uid": 10100, "filesystem": "ext4", "vectors": count,
                  "assertions": int(match[1]) if match else None, "elapsed_s": round(time.monotonic() - started, 3),
                  "inputs_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in inputs.items()},
                  "limits": "Native primitive on synthetic data; not authentication, real bit-rot, ledger recovery, GUI or power-cut proof."}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(output, end="")
        return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
