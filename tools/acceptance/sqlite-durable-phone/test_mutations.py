#!/usr/bin/env python3
"""Five focused must-fail controls of this acceptance fixture, on one frozen closure."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("durable_phone_packager", HERE / "check.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
CHANGES = (
    ("post-parent-confirm", "sqlite_durable.py", "    def _confirm(self):\n", "    def _confirm(self):\n        return\n",
     "test_post_parent_sync_is_uncertain_but_readable"),
    ("pre-parent-sync", "sqlite_durable.py", "        if wrote:\n            try:\n                sync_directory(self.directory)",
     "        if False and wrote:\n            try:\n                sync_directory(self.directory)", "test_pre_parent_sync_rolls_back"),
    ("poison-reuse", "sqlite_durable.py", "        if self.poisoned:\n", "        if False and self.poisoned:\n",
     "test_native_commit_failure_poison_and_reopen"),
    ("constructor-close", "sqlite_durable.py", "            super().close()\n            raise",
     "            pass\n            raise", "test_helper_constructor_failures_close_descriptors"),
    # the barrier before any spool file is removed (bounded ingest: once, before the first removal page; spool-safety
    # 2026-11-24: before the removals; before that: "if consumed:")
    ("dedup-barrier", "message_store.py", "                self.db.barrier()\n                confirmed = True\n",
     "                pass\n                confirmed = True\n", "test_post_ingest_then_failed_dedup_barrier_and_healthy_retry"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="also save the detailed JSON receipt")
    args = parser.parse_args()
    results = []
    with tempfile.TemporaryDirectory(prefix="sqlite-durable-frozen-") as captured:
        captured = Path(captured)
        closure, digest = package.stage(captured, package.NATIVE_SOURCE, package.NATIVE_SHA256, "cc")
        for name, leaf, old, new, target in (("control", None, None, None, None), *CHANGES):
            with tempfile.TemporaryDirectory(prefix="sqlite-durable-host-") as private:
                private = Path(private)
                shutil.copytree(captured, private, dirs_exist_ok=True)
                if leaf:
                    path = private / leaf
                    text = path.read_text()
                    if text.count(old) != 1:
                        raise ValueError("mutation no longer matches exactly once: " + name)
                    path.write_text(text.replace(old, new, 1))
                    changed = json.loads((private / "source-closure.json").read_text())
                    changed["files"][leaf]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    (private / "source-closure.json").write_text(json.dumps(changed, sort_keys=True) + "\n")
                data = private / "data"
                data.mkdir()
                env = os.environ.copy()
                env["CAL_TEST_TMPDIR"] = str(data)
                run = subprocess.run([sys.executable, "-B", str(private / "sqlite-durable-acceptance"), "--host", "--native"],
                                     env=env, capture_output=True, text=True, timeout=30)
                rows = [json.loads(line.split(" ", 1)[1]) for line in run.stdout.splitlines()
                        if line.startswith("SQLITE_DURABLE_ACCEPTANCE ")]
                if len(rows) != 1 or not rows[0]["cleanup"] or rows[0]["skipped"]:
                    raise AssertionError(name + ": incomplete fixture or cleanup\n" + run.stdout + run.stderr)
                if target:
                    caught = run.returncode != 0 and any(marker + target in run.stderr for marker in ("FAIL: ", "ERROR: "))
                else:
                    caught = run.returncode == 0 and rows[0]["result"] == "PASS"
                if not caught:
                    raise AssertionError(name + ": control did not behave as required\n" + run.stdout + run.stderr)
                results.append(dict(name=name, target=target, fixture=rows[0], output=run.stderr))
                print(name + (" PASS" if not target else " caught"))
        report = dict(result="PASS", host_only=True, control_passed=True, mutations_total=5, mutations_caught=5,
                      source_closure=closure, closure_sha256=digest, results=results)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("PASS: healthy control and all 5 targeted mutation failures completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
