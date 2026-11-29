"""Run the real suite runner in tiny disposable checkouts: colliding labels must never share evidence."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATHS = ("tools/acceptance/journal/test_snapshot_inputs.py",
         "tools/acceptance/sim-lock/test_snapshot_inputs.py")


class SuiteIdentity(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="suite-identity-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "tools").mkdir()
        (self.root / "tests").mkdir()
        shutil.copyfile(ROOT / "tools/test-all.sh", self.root / "tools/test-all.sh")
        (self.root / "tools/test-inputs.sh").write_text('''#!/bin/sh
if [ "${1:-}" = --pairs ]; then echo 'py-snapshot_inputs synthetic-input'; exit 0; fi
printf '%s\\n' "$*" >>"$FAKE_INPUT_LOG"
if [ "${FAKE_MISSING:-}" = 1 ]; then echo 'missing synthetic-input: synthetic-only fixture'; fi
''')
        self.sync = self.root / "sync"
        self.sync.mkdir()
        for index, path in enumerate(PATHS):
            target = self.root / path
            target.parent.mkdir(parents=True)
            target.write_text('''import os,signal,time,unittest
from pathlib import Path
INDEX = %d
sync = Path(os.environ['FAKE_SYNC'])
(sync / str(INDEX)).touch()
if os.environ['FLIP_TEST_JOBS'] != '1':
    end=time.monotonic()+5
    while len(list(sync.iterdir())) < 2 and time.monotonic() < end: time.sleep(.01)
if INDEX == 0: time.sleep(.2)
if INDEX == 1 and os.environ.get('FAKE_KILL_CHILD'):
    parent=os.getppid()
    command=Path('/proc/'+str(parent)+'/cmdline').read_bytes().split(b'\\0')
    expected=str(Path(__file__).resolve().parents[3]/'tools/test-all.sh').encode()
    assert b'--py-one' in command and expected in command, 'not the private suite child'
    print('CHILD_TERMINATION_MARKER',flush=True)
    os.kill(parent,signal.SIGKILL)
    raise SystemExit(0)
class Synthetic(unittest.TestCase):
    def test_result(self):
        if os.environ.get('FAKE_SKIP'): self.skipTest('synthetic explicit skip')
        passed=bool(os.environ.get('FAKE_ALL_PASS')) or (INDEX == 0 and not os.environ.get('FAKE_ALL_FAIL'))
        print('SUITE_'+str(INDEX),flush=True)
        print('PASS_MARKER' if passed else 'FAIL_MARKER',flush=True)
        self.assertTrue(passed,'synthetic intended failure')
if __name__ == '__main__': unittest.main()
''' % index)

    def run_suites(self, jobs, missing=False, both_fail=False, completion=None, launcher=False, kill=False,
                   launch_before=False, skip=False, strict=False):
        env = os.environ.copy()
        env.update(FLIP_TEST_JOBS=str(jobs), FLIP_TEST_INPUTS="check", FAKE_SYNC=str(self.sync),
                   FAKE_INPUT_LOG=str(self.root / "input.log"), FAKE_MISSING="1" if missing else "",
                   FAKE_ALL_FAIL="1" if both_fail else "", FAKE_ALL_PASS="1" if launcher else "",
                   FAKE_KILL_CHILD="1" if kill else "", FAKE_SKIP="1" if skip else "",
                   FLIP_STRICT_SKIPS="1" if strict else "")
        if completion is not None or launcher or launch_before:
            # Corrupt only the private producer boundary; execute the actual parent aggregator unchanged.
            wrapper = self.root / "commands"
            wrapper.mkdir(exist_ok=True)
            sh = wrapper / "sh"
            sh.write_text('''#!/bin/sh
if [ "${2:-}" = --py-one ]; then
    if [ -n "${FAKE_LAUNCH_BEFORE:-}" ]; then exit 42; fi
    /bin/sh "$@"
    status=$?
    case "$4" in *sim-lock/*)
        if [ -n "${FAKE_COMPLETION_REWRITE:-}" ]; then
            out=$FLIP_TEST_TMP/py/$4/out
            sed '/^COUNT/d' "$out" >"$out.rewritten"
            printf '%s' "$FAKE_COMPLETION_RECORD" >>"$out.rewritten"
            mv "$out.rewritten" "$out"
        fi
        if [ -n "${FAKE_LAUNCH_FAILURE:-}" ]; then exit 42; fi ;;
    esac
    exit "$status"
fi
exec /bin/sh "$@"
''')
            sh.chmod(0o755)
            env.update(PATH=str(wrapper) + os.pathsep + env["PATH"],
                       FAKE_COMPLETION_REWRITE="1" if completion is not None else "",
                       FAKE_COMPLETION_RECORD=completion or "", FAKE_LAUNCH_FAILURE="1" if launcher else "",
                       FAKE_LAUNCH_BEFORE="1" if launch_before else "")
        run = subprocess.run(["sh", str(self.root / "tools/test-all.sh"), "py-snapshot_inputs"],
                             env=env, capture_output=True, text=True, timeout=30)
        for name in re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M):
            self.addCleanup(shutil.rmtree, name, ignore_errors=True)
        return run

    def assert_independent(self, run):
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("1/2 suites passed", run.stdout)
        lines = [line for line in run.stdout.splitlines() if re.match(r"^  (?:ok|FAIL) ", line)]
        self.assertEqual(len(lines), 2, run.stdout)
        for line, path in zip(lines, PATHS):
            self.assertEqual(sum(path in line for line in lines), 1, run.stdout)
            self.assertIn(path, line, "suite reports must retain discovery order")
        kept = re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)
        self.assertEqual(len(kept), 1, run.stdout)
        logs = list(Path(kept[0]).rglob("log"))
        self.assertEqual(len(logs), 1, logs)
        self.assertEqual(logs[0].relative_to(Path(kept[0])).as_posix(), "py/" + PATHS[1] + "/log")
        evidence = logs[0].read_text()
        self.assertIn("FAIL_MARKER", evidence)
        self.assertNotIn("PASS_MARKER", evidence)
        # Existing basename selectors and --pairs dependency aliases still select both paths.
        self.assertEqual((self.root / "input.log").read_text().strip(), "--check synthetic-input")

    def test_parallel_collision_keeps_one_pass_one_failure(self):
        self.assert_independent(self.run_suites(2))

    def test_sequential_collision_has_identical_counts_and_evidence(self):
        self.assert_independent(self.run_suites(1))

    def test_missing_legacy_dependency_holds_both_suites(self):
        run = self.run_suites(2, missing=True)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("0/2 suites passed", run.stdout)
        for path in PATHS:
            self.assertIn(path, run.stdout)
        self.assertFalse(list(self.sync.iterdir()), "held suites must not execute")

    def test_both_failures_keep_distinct_evidence_in_both_modes(self):
        for jobs in (1, 2):
            with self.subTest(jobs=jobs):
                run = self.run_suites(jobs, both_fail=True)
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertIn("0/2 suites passed", run.stdout)
                lines = [line for line in run.stdout.splitlines() if re.match(r"^  FAIL ", line)]
                self.assertEqual(len(lines), 2, run.stdout)
                for line, path in zip(lines, PATHS):
                    self.assertIn(path, line)
                kept = Path(re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)[0])
                self.assertEqual(len(list(kept.rglob("log"))), 2)
                for index, path in enumerate(PATHS):
                    evidence = (kept / "py" / path / "log").read_text()
                    self.assertIn("FAIL_MARKER", evidence)
                    self.assertIn("SUITE_" + str(index), evidence)
                    self.assertNotIn("SUITE_" + str(1 - index), evidence)

    def assert_incomplete(self, run):
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("1/2 suites passed", run.stdout)
        lines = [line for line in run.stdout.splitlines() if re.match(r"^  (?:ok|FAIL) ", line)]
        self.assertEqual(len(lines), 2, run.stdout)
        self.assertIn("ok", lines[0])
        self.assertIn(PATHS[0], lines[0])
        self.assertIn("FAIL", lines[1])
        self.assertIn(PATHS[1], lines[1])
        self.assertIn("incomplete", lines[1])
        kept = Path(re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)[0])
        evidence = kept / "py" / PATHS[1]
        self.assertTrue((evidence / "out").exists(), run.stdout)
        self.assertIn("incomplete", (evidence / "result").read_text())

    def test_killed_child_is_incomplete_not_a_partial_green(self):
        run = self.run_suites(2, kill=True)
        self.assert_incomplete(run)
        self.assertIn("launcher", run.stderr)
        kept = Path(re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)[0])
        self.assertIn("CHILD_TERMINATION_MARKER", (kept / "py" / PATHS[1] / "log").read_text())

    def test_invalid_missing_and_duplicate_completion_records(self):
        records = ("", "COUNT wrong 0 0\n", "COUNT 1 0 0\nCOUNT 1 0 0\n", "COUNT -1 0 0\n",
                   "COUNT 2 0 0\n", "COUNT 1 0 1\n", "COUNT 01 0 0\n", "COUNT 1 0 0 extra\n",
                   "COUNT 1 0 0\n")  # canonical numbers still cannot contradict the producer's FAIL row
        for record in records:
            with self.subTest(record=record):
                self.assert_incomplete(self.run_suites(2, completion=record))

    def test_launcher_failure_after_complete_outputs_cannot_pass(self):
        run = self.run_suites(2, launcher=True)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("2/3 suites passed", run.stdout)
        self.assertRegex(run.stdout, r"(?m)^  FAIL +parallel-python-runner ")
        self.assertIn("launcher", run.stderr)
        kept = Path(re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)[0])
        self.assertIn("launcher", (kept / "parallel-python-runner.log").read_text())

    def test_launch_failure_accounts_for_every_unstarted_path(self):
        run = self.run_suites(2, launch_before=True)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("0/2 suites passed", run.stdout)
        lines = [line for line in run.stdout.splitlines() if re.match(r"^  FAIL ", line)]
        self.assertEqual(len(lines), 2, run.stdout)
        kept = Path(re.findall(r"^logs of the failed suites: (.+)$", run.stdout, re.M)[0])
        for line, path in zip(lines, PATHS):
            self.assertIn(path, line)
            self.assertIn("incomplete", (kept / "py" / path / "result").read_text())
        self.assertIn("launcher", (kept / "parallel-python-runner.log").read_text())
        self.assertFalse(list(self.sync.iterdir()))

    def test_explicit_test_skips_keep_existing_strict_policy(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                run = self.run_suites(2, skip=True, strict=strict)
                self.assertEqual(run.returncode, 2 if strict else 0, run.stdout + run.stderr)
                self.assertIn("0/2 suites passed" if strict else "2/2 suites passed", run.stdout)
                self.assertIn("skipped tests (not run, prove nothing):", run.stdout)
                for path in PATHS:
                    self.assertIn(path, run.stdout)


if __name__ == "__main__":
    unittest.main()
