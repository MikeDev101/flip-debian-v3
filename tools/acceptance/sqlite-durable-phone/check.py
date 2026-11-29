#!/usr/bin/env python3
"""Stage a frozen flat source closure; explicit --run is required for handset execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIB = "build/rootfs-overlay/usr/local/lib/flip/"
ATOMIC = ROOT / "tools/platform/atomic-file"
sys.path.insert(0, str(ATOMIC))
from native_test_support import build_component
SOURCES = {leaf: LIB + leaf for leaf in ("sqlite_durable.py", "message_store.py", "call_store.py", "person.py",
                                       "flip_journal.py", "sms_pdu.py", "gsm_national.py")}
SOURCES.update({leaf: "tools/telephony/mms/" + leaf for leaf in ("mms_store.py", "mms_pdu.py", "mms_net.py", "flip-mms")})
SOURCES.update({"sqlite-durable-acceptance": "tools/acceptance/sqlite-durable-phone/sqlite-durable-acceptance",
                "check.py": "tools/acceptance/sqlite-durable-phone/check.py",
                "run-phone-fixtures.sh": "tools/ux/calendar/run-phone-fixtures.sh"})
SOURCES.update({leaf: "tools/platform/atomic-file/" + leaf for leaf in ("flip_atomic.py", "flip_atomic.c", "flip_write_file.h", "native_test_support.py")})
NATIVE_SOURCE = ROOT / "tools/platform/sqlite-durability/native-review/fault.c"
NATIVE_SHA256 = "d7d8a0f5d74b5b82e128829640a29c7fb98173239d3e428ea41cd7bbcdc0c6e7"


def stage(directory, native_source=None, native_sha256=None, compiler=None, *, architecture="host"):
    """Read each source ONCE; hash and ship precisely those captured bytes."""
    closure = {"files": {}}
    for leaf, source in SOURCES.items():
        data = (ROOT / source).read_bytes()
        output = directory / leaf
        output.write_bytes(data)
        output.chmod(0o755 if leaf in ("sqlite-durable-acceptance", "run-phone-fixtures.sh") else 0o644)
        closure["files"][leaf] = dict(source=source, sha256=hashlib.sha256(data).hexdigest())
    library, component = build_component(directory, compiler=compiler or ("cc" if architecture == "host" else "arm-linux-gnueabihf-gcc"), source_dir=directory, architecture=architecture)
    closure["atomic_build"] = component
    closure["files"][library.name] = dict(source="compiled from staged flip_atomic.c + flip_write_file.h", sha256=component["sha256"])
    if native_source:
        data = native_source.read_bytes()
        if hashlib.sha256(data).hexdigest() != native_sha256:
            raise ValueError("native interposer source does not match its reviewed hash")
        source = directory / "fault.c"
        source.write_bytes(data)
        binary = directory / "sqlite-durable-fault.so"
        command = [compiler, "-shared", "-fPIC", "-std=c11", "-Wall", "-Wextra", "-Werror",
                   "-DSQLITE_AUDIT_NO_WRITE_TRACE", str(source), "-ldl", "-o", str(binary)]
        subprocess.run(command, check=True, capture_output=True, text=True)
        compiler_file = Path(shutil.which(compiler)).resolve()
        closure["native_build"] = dict(compiler=compiler,
            compiler_sha256=hashlib.sha256(compiler_file.read_bytes()).hexdigest(),
            compiler_version=subprocess.check_output([compiler, "--version"], text=True).splitlines()[0],
            flags=command[1:7] + ["-DSQLITE_AUDIT_NO_WRITE_TRACE", "-ldl"])
        closure["files"][source.name] = dict(source=str(native_source), sha256=native_sha256)
        closure["files"][binary.name] = dict(source="compiled from fault.c",
                                                sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
    encoded = (json.dumps(closure, indent=2, sort_keys=True) + "\n").encode()
    (directory / "source-closure.json").write_bytes(encoded)
    return closure, hashlib.sha256(encoded).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--host", action="store_true", help="isolated native host test; never contacts phone")
    mode.add_argument("--run", action="store_true", help="explicitly run the fixture on the USB-connected phone")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--native", action="store_true", help="compile and test native C sync-failure injection")
    parser.add_argument("--native-source", type=Path, help="explicit reviewed source override; requires --native-sha256")
    parser.add_argument("--native-sha256", help="reviewed hash for a source override")
    parser.add_argument("--cc", help="C compiler; default cc on host, arm-linux-gnueabihf-gcc for phone")
    args = parser.parse_args()
    if (args.native_source or args.native_sha256 or args.cc) and not args.native:
        parser.error("native options require --native")
    if args.native_source and not args.native_sha256:
        parser.error("a source override requires its reviewed --native-sha256")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="sqlite-durable-host-") as temporary:
        directory = Path(temporary)
        closure, digest = stage(directory, (args.native_source or NATIVE_SOURCE) if args.native else None,
                                args.native_sha256 or NATIVE_SHA256,
                                args.cc or ("cc" if args.host else "arm-linux-gnueabihf-gcc"),
                                architecture="host" if args.host else "arm")
        if args.host:
            data = directory / "data"
            data.mkdir(mode=0o700)
            env = os.environ.copy()
            env.update(CAL_TEST_TMPDIR=str(data), PYTHONDONTWRITEBYTECODE="1")
            command = [sys.executable, "-B", str(directory / "sqlite-durable-acceptance"), "--host"]
            if args.native:
                command.append("--native")
        else:
            env = os.environ.copy()
            command = [str(ROOT / "tools/flip"), "run", *map(str, sorted(directory.iterdir())), "--",
                       "sh ./run-phone-fixtures.sh --program sqlite-durable-acceptance" +
                       (" --native" if args.native else "")]
        run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
        text = run.stdout + run.stderr
        rows = [json.loads(line.removeprefix("SQLITE_DURABLE_ACCEPTANCE "))
                for line in run.stdout.splitlines() if line.startswith("SQLITE_DURABLE_ACCEPTANCE ")]
        passed = run.returncode == 0 and len(rows) == 1 and rows[0]["result"] == "PASS" and \
                 rows[0]["closure_sha256"] == digest and rows[0]["cleanup"] and \
                 rows[0]["tests"] == 16 and rows[0]["native_commit_fault"] == args.native and \
                 rows[0]["skipped"] == (0 if args.native else 3)
        if not args.host:
            passed = passed and rows[0]["uid"] == 10100 and "fixture filesystem=ext4\n" in text and \
                     "private persistent fixture directory empty" in text
        report = dict(result="PASS" if passed else "FAIL", host_only=args.host,
                      elapsed_s=round(time.monotonic() - started, 3), exit_status=run.returncode,
                      source_closure=closure, closure_sha256=digest, fixture=rows,
                      uid=rows[0]["uid"] if rows else None,
                      filesystem="ext4" if "fixture filesystem=ext4\n" in text else "not measured",
                      output=text, native_commit_fault=args.native,
                      limits="Python parent-sync faults and separately named simulated COMMIT routing; "
                             + ("native C sync failure during COMMIT is included. " if args.native else "no native C COMMIT fault. ")
                             + "No power cut, modem, network, GUI, or send acceptance is tested.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(text, end="")
    print(report["result"], "native-host fixture" if args.host else "handset fixture")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
