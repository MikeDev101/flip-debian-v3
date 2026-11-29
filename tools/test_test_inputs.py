#!/usr/bin/python3 -B
"""tools/test-all.sh with its inputs (tools/test-inputs.sh) missing: the suites that read a missing input are not run,
are named with it and count in the exit status; the others run, under a short private TMPDIR whatever the caller's
is. Runs both scripts from a scratch tree with stand-in suites (FLIP_TEST_INPUTS=check: nothing is made)."""
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parent
PASS = "import os, unittest\nclass T(unittest.TestCase):\n    def test(self):\n%s        pass\nunittest.main()\n"
SHORT_TMP = "        t = os.environ['TMPDIR']\n        assert t.startswith('/tmp/flip-test.') and len(t) < 30, t\n"
SUITES = {  # stand-ins named like the real suites the input table lists
    "platform/multi-model/test_multi_model.py": "",            # super
    "ux/music/test_index.py": "",                              # ffmpeg
    "ux/audio-session-ownership/test_session_ownership.py": "",  # gui, ffmpeg, bionic, android-rt
    "platform/multi-model/test_rescue_console.py": "",  # busybox: present here
    "x/test_plain.py": SHORT_TMP,                              # no input
}


def kept_log(kept, source):
    """A failed Python suite's kept log: under its tracked source path (two suites with one basename never share it)."""
    return Path(kept) / "py" / source / "log"


class MissingInputs(unittest.TestCase):
    def test_suites_with_a_missing_input_are_named_and_not_run(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            for script in ("test-all.sh", "test-inputs.sh"):
                (root / "tools").mkdir(exist_ok=True)
                shutil.copy2(TOOLS / script, root / "tools" / script)
            (root / "build").mkdir()
            (root / "build/busybox.static").write_bytes(b"\x7fELF")
            for path, body in SUITES.items():
                (root / "tools" / path).parent.mkdir(parents=True, exist_ok=True)
                (root / "tools" / path).write_text(PASS % body)
            long_tmp = root / ("t" * 120)
            long_tmp.mkdir()
            env = dict(os.environ, FLIP_TEST_INPUTS="check", TMPDIR=str(long_tmp))
            run = subprocess.run(["sh", "tools/test-all.sh", "py-"], cwd=root, env=env, capture_output=True, text=True,
                                 timeout=120)
            out = run.stdout
            self.assertEqual(run.returncode, 3, out + run.stderr)
            held = (("py-multi_model", "super", "tools/platform/multi-model/test_multi_model.py"),
                    ("py-session_ownership", "gui", "tools/ux/audio-session-ownership/test_session_ownership.py"),
                    ("py-index", "ffmpeg", "tools/ux/music/test_index.py"))
            for suite, input_, source in held:
                self.assertRegex(out, r"(?m)^  -     %s +not run: %s is missing \[%s\]$" % (suite, input_, re.escape(source)))
            self.assertRegex(out, r"(?m)^  ok    py-plain ")
            self.assertRegex(out, r"(?m)^  ok    py-rescue_console ")
            self.assertRegex(out, r"(?m)^missing super: dump/super\.img")
            self.assertRegex(out, r"(?m)^missing android-rt: .*made by: build/extract-android-rt\.sh")
            self.assertIn("not run, input missing (tools/test-inputs.sh says how to make it): " +
                          " ".join(f"{suite}[{source}]({input_})" for suite, input_, source in held), out)
            self.assertRegex(out, r"(?m)^2/5 suites passed$")
            self.assertFalse((root / "build/gui").exists(), "check mode made something")


class LogoInput(unittest.TestCase):
    """The extractor reads the logo partition next to the super: a super alone is not a complete stock input."""
    def check(self, root, *names):
        return subprocess.run(["sh", "tools/test-inputs.sh", "--check", *names], cwd=root, capture_output=True,
                              text=True, timeout=60)

    def test_a_super_without_its_logo_is_named_missing(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "tools").mkdir(); (root / "build").mkdir(); (root / "dump").mkdir()
            shutil.copy2(TOOLS / "test-inputs.sh", root / "tools/test-inputs.sh")
            (root / "dump/super.img").write_bytes(b"super")
            run = self.check(root, "super", "logo")
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertRegex(run.stdout, r"(?m)^missing logo: dump/logo\.img, the logo partition .*; not there$")
            self.assertNotIn("missing super", run.stdout)
            (root / "dump/logo.img").write_bytes(b"logo")
            self.assertEqual(self.check(root, "super", "logo").returncode, 0)

    def test_the_whole_run_holds_the_runtime_suite_without_the_logo_and_runs_the_rest(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            for script in ("test-all.sh", "test-inputs.sh"):
                (root / "tools").mkdir(exist_ok=True)
                shutil.copy2(TOOLS / script, root / "tools" / script)
            (root / "build").mkdir(); (root / "dump").mkdir()
            (root / "dump/super.img").write_bytes(b"super")                     # the super alone: no logo
            runtime = "tools/platform/android-rt/test_android_rt.py"
            for path in (runtime, "tools/x/test_plain.py"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text(PASS % "")
            run = subprocess.run(["sh", "tools/test-all.sh", "py-"], cwd=root, capture_output=True, text=True,
                                 env=dict(os.environ, FLIP_TEST_INPUTS="check"), timeout=120)
            self.assertNotEqual(run.returncode, 0, run.stdout)                  # held suites count: never green
            self.assertRegex(run.stdout, r"(?m)^  -     py-android_rt +not run: logo is missing \[%s\]$" % re.escape(runtime))
            self.assertIn(f"py-android_rt[{runtime}](logo)", run.stdout)
            self.assertRegex(run.stdout, r"(?m)^missing logo: dump/logo\.img")
            self.assertRegex(run.stdout, r"(?m)^  ok    py-plain ")                # the independent suite still runs
            self.assertRegex(run.stdout, r"(?m)^1/2 suites passed$")


class FailedLogsKept(unittest.TestCase):
    def test_a_failed_suites_log_outlives_the_run(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "tools/x").mkdir(parents=True)
            for script in ("test-all.sh", "test-inputs.sh"):
                shutil.copy2(TOOLS / script, root / "tools" / script)
            (root / "tools/x/test_broken.py").write_text(PASS % "        self.fail('marker 4711')\n")
            run = subprocess.run(["sh", "tools/test-all.sh", "py-broken"], cwd=root, capture_output=True, text=True,
                                 env=dict(os.environ, FLIP_TEST_INPUTS="check"), timeout=120)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            kept = re.search(r"(?m)^logs of the failed suites: (\S+)$", run.stdout)
            self.assertIsNotNone(kept, run.stdout)
            try:
                self.assertIn("marker 4711", kept_log(kept.group(1), "tools/x/test_broken.py").read_text())
            finally:
                shutil.rmtree(kept.group(1), ignore_errors=True)


class Parallel(unittest.TestCase):
    """FLIP_TEST_JOBS=N runs the Python suites N at a time: the same suites, counts, skips, exit status and kept logs
    as one at a time (the default)."""
    def run_all(self, root, jobs):
        return subprocess.run(["sh", "tools/test-all.sh", "py-"], cwd=root, capture_output=True, text=True,
                              env=dict(os.environ, FLIP_TEST_INPUTS="check", FLIP_TEST_JOBS=str(jobs)), timeout=180)

    def test_parallel_counts_as_sequential(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            for script in ("test-all.sh", "test-inputs.sh"):
                (root / "tools").mkdir(exist_ok=True); shutil.copy2(TOOLS / script, root / "tools" / script)
            for n in range(6):
                (root / f"tools/x{n}").mkdir(parents=True)
                (root / f"tools/x{n}/test_ok{n}.py").write_text(PASS % SHORT_TMP)
            (root / "tools/y").mkdir()
            (root / "tools/y/test_broken.py").write_text(PASS % "        self.fail('marker 9031')\n")
            (root / "tools/y/test_skips.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('no device')\n    def test(self): pass\n"
                "    def test_b(self): pass\nunittest.main()\n")
            one, four = self.run_all(root, 1), self.run_all(root, 4)
            # the whole report, word for word and in the same order, but for timings and the kept logs' directory
            same = lambda run: re.sub(r"in [0-9.]+s", "in Ns", re.sub(r"/tmp/flip-test-failed\.\S+", "KEPT", run.stdout))
            self.assertEqual(same(one), same(four))
            self.assertEqual(len(re.findall(r"(?m)^  (ok|FAIL) ", four.stdout)), 8)
            self.assertEqual(one.returncode, four.returncode); self.assertEqual(four.returncode, 1)
            for run in (one, four):
                self.assertIn("7/8 suites passed", run.stdout)
                self.assertIn("py-skips[tools/y/test_skips.py](1)", run.stdout)
                kept = re.search(r"(?m)^logs of the failed suites: (\S+)$", run.stdout)
                self.assertIsNotNone(kept, run.stdout)
                try:
                    self.assertIn("marker 9031", kept_log(kept.group(1), "tools/y/test_broken.py").read_text())
                finally:
                    shutil.rmtree(kept.group(1), ignore_errors=True)

    def test_bad_job_count_is_refused(self):
        run = subprocess.run(["sh", str(TOOLS / "test-all.sh"), "no-such-suite"], capture_output=True, text=True,
                             env=dict(os.environ, FLIP_TEST_INPUTS="check", FLIP_TEST_JOBS="x"), timeout=120)
        self.assertEqual(run.returncode, 2)


class EverySuiteRunsSomething(unittest.TestCase):
    def test_no_tests_fails_and_tests_dir_modules_run_without_a_main(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "tools/x").mkdir(parents=True); (root / "tests").mkdir()
            for script in ("test-all.sh", "test-inputs.sh"):
                shutil.copy2(TOOLS / script, root / "tools" / script)
            (root / "tools/x/test_empty.py").write_text("import unittest\nunittest.main()\n")   # runs nothing
            (root / "tests/test_module.py").write_text(           # no main: run as a module, it must run its test
                "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        self.fail('marker 815')\n")
            run = subprocess.run(["sh", "tools/test-all.sh", "empty"], cwd=root, capture_output=True, text=True,
                                 env=dict(os.environ, FLIP_TEST_INPUTS="check"), timeout=120)
            self.assertRegex(run.stdout, r"(?m)^  FAIL  py-empty ")
            run = subprocess.run(["sh", "tools/test-all.sh", "tests-module"], cwd=root, capture_output=True, text=True,
                                 env=dict(os.environ, FLIP_TEST_INPUTS="check"), timeout=120)
            self.assertRegex(run.stdout, r"(?m)^  FAIL  tests-module ")
            kept = re.search(r"(?m)^logs of the failed suites: (\S+)$", run.stdout)
            try:
                self.assertIn("marker 815", kept_log(kept.group(1), "tests/test_module.py").read_text())
            finally:
                shutil.rmtree(kept.group(1), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
