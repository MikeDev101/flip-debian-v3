"""flip-power-record: the shutdown provenance record and the wrapper dispatch, on the host and as a static ARM
binary under qemu-arm. Only a stand-in "original command" is ever executed; nothing here can shut anything down.
python3 -I tools/platform/power-provenance/test_power_record.py"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SOURCE = HERE / "flip-power-record.c"
STAND_IN = r'''
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    const char *out = getenv("STANDIN_OUT"); FILE *f = fopen(out, "a"); if (!f) return 99;
    fprintf(f, "argc=%d", argc); for (int i = 0; i < argc; i++) fprintf(f, "|%s", argv[i]); fprintf(f, "\n");
    if (getenv("STANDIN_SIGPIPE")) { struct sigaction a; sigaction(SIGPIPE, NULL, &a); fprintf(f, "sigpipe=%s\n", a.sa_handler == SIG_IGN ? "ignored" : a.sa_handler == SIG_DFL ? "default" : "handler"); }
    fclose(f);
    const char *code = getenv("STANDIN_EXIT"); return code ? atoi(code) : 0;
}
'''
LINE = re.compile(r"^v1 time=\d+ uptime=[0-9.]+ boot=[0-9a-f-]+ action=([a-z0-9-]+) runlevel=([016-]) chain=(\S+)$")


class PowerRecord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-power-build-")
        b = Path(cls.build.name)
        strict = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-DFLIP_POWER_TEST"]
        cls.tool = b / "flip-power-record"
        subprocess.run(["cc", *strict, "-o", str(cls.tool), str(SOURCE)], check=True)
        subprocess.run(["cc", *strict[:-1], "-o", str(b / "production"), str(SOURCE)], check=True)   # no seams: must build too
        cls.production = b / "production"
        cls.sanitized = b / "sanitized"
        subprocess.run(["cc", *strict, "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-o", str(cls.sanitized), str(SOURCE)], check=True)
        (b / "standin.c").write_text(STAND_IN)
        cls.standin = b / "standin"
        subprocess.run(["cc", "-O2", "-o", str(cls.standin), str(b / "standin.c")], check=True)
        cls.arm = None
        if shutil.which("arm-linux-gnueabihf-gcc") and shutil.which("qemu-arm"):
            cls.arm = b / "flip-power-record-arm"
            subprocess.run(["arm-linux-gnueabihf-gcc", "-static", *strict, "-o", str(cls.arm), str(SOURCE)], check=True)
            cls.arm_standin = b / "standin-arm"
            subprocess.run(["arm-linux-gnueabihf-gcc", "-static", "-O2", "-o", str(cls.arm_standin), str(b / "standin.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-power-")
        root = Path(self.tmp.name)
        self.logs, self.real, self.bin = root / "logs", root / "real", root / "bin"
        for d in (self.logs, self.real, self.bin):
            d.mkdir()
        self.out = root / "standin.out"
        for name in ("reboot", "poweroff", "halt", "shutdown"):
            shutil.copy(self.standin, self.real / name)
            os.symlink(self.tool, self.bin / name)
        self.log = self.logs / "shutdown-requests.log"

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **extra):
        values = dict(os.environ, FLIP_POWER_DIR=str(self.logs), FLIP_POWER_REAL_DIR=str(self.real), STANDIN_OUT=str(self.out))
        values.update(extra)
        return values

    def run_tool(self, argv, executable=None, **extra):
        return subprocess.run(argv, executable=str(executable or self.tool), env=self.env(**extra), capture_output=True, text=True, timeout=20)

    def lines(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_each_command_is_recorded_and_the_original_gets_the_exact_argv(self):
        for name in ("reboot", "poweroff", "halt", "shutdown"):
            self.out.unlink(missing_ok=True)
            invoked = str(self.bin / name)
            run = self.run_tool([invoked, "-f", "now"], executable=self.bin / name, STANDIN_EXIT="7")
            self.assertEqual(run.returncode, 7, run.stderr)                       # the original's status
            self.assertEqual(run.stderr, "")
            self.assertEqual(self.out.read_text(), "argc=3|%s|-f|now\n" % invoked)  # argv[0] exactly as it was called
            action, runlevel, chain = LINE.match(self.lines()[-1]).groups()
            self.assertEqual((action, runlevel), (name, "-"))
            self.assertTrue(chain.startswith("%d:" % os.getpid()), chain)         # the caller first
        self.assertEqual(len(self.lines()), 4)
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)
        # argv[0] without a directory, as a shell would pass it
        self.out.unlink()
        run = self.run_tool(["halt", "-p"], executable=self.bin / "halt")
        self.assertEqual(self.out.read_text(), "argc=2|halt|-p\n")

    def test_three_names_may_lead_to_one_original_binary(self):
        """The SysV layout: reboot and poweroff are links to halt, which reads argv[0]."""
        for name in ("reboot", "poweroff"):
            os.unlink(self.real / name); os.symlink("halt", self.real / name)
        for name in ("halt", "reboot", "poweroff"):
            self.out.unlink(missing_ok=True)
            run = self.run_tool([name], executable=self.bin / name)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(self.out.read_text(), "argc=1|%s\n" % name)            # the one binary sees the name it was called by
        self.assertEqual([LINE.match(line).group(1) for line in self.lines()], ["halt", "reboot", "poweroff"])

    def test_arguments_and_environment_never_reach_the_record(self):
        run = self.run_tool(["shutdown", "-r", "+5", "SECRET-ARGUMENT 5550100"], executable=self.bin / "shutdown", SECRET_ENV="SECRET-ENVIRONMENT")
        self.assertEqual(run.returncode, 0)
        text = self.log.read_text()
        for leaked in ("SECRET", "5550100", "+5", "-r"):
            self.assertNotIn(leaked, text)
        self.assertIn("SECRET-ARGUMENT 5550100", self.out.read_text())            # ...while the original got them

    def test_record_only_modes(self):
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"]).returncode, 0)
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "0"]).returncode, 0)
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "reboot2-rescue"]).returncode, 0)
        got = [LINE.match(line).groups()[:2] for line in self.lines()]
        self.assertEqual(got, [("stop", "6"), ("stop", "0"), ("reboot2-rescue", "-")])
        self.assertFalse(self.out.exists())                                       # nothing was executed
        for bad in (["--stop", "5"], ["--stop", "66"], ["--stop"], ["--request", "Has Space"], ["--request", "x" * 16],
                    ["--request", "a=b"], ["--request", ""], [], ["--bogus"], ["--stop", "6", "extra"]):
            run = self.run_tool(["flip-power-record", *bad])
            self.assertEqual(run.returncode, 2, bad)
            self.assertIn("usage", run.stderr)
        self.assertEqual(len(self.lines()), 3)
        # An unknown invocation name is not a command to wrap.
        os.symlink(self.tool, self.bin / "telinit")
        run = self.run_tool([str(self.bin / "telinit"), "6"], executable=self.bin / "telinit")
        self.assertEqual(run.returncode, 2); self.assertFalse(self.out.exists())

    def test_a_failed_record_never_stops_the_original_command(self):
        cases = {
            "fsync": dict(FLIP_POWER_FAULT="fsync"), "dirsync": dict(FLIP_POWER_FAULT="dirsync"),
            "write-fail": dict(FLIP_POWER_FAULT="write-fail"), "lock": dict(FLIP_POWER_FAULT="lock"),
            "missing directory": dict(FLIP_POWER_DIR=str(self.logs / "absent")),
        }
        for label, extra in cases.items():
            self.out.unlink(missing_ok=True)
            run = self.run_tool(["reboot"], executable=self.bin / "reboot", STANDIN_EXIT="3", **extra)
            self.assertEqual(run.returncode, 3, label)
            self.assertEqual(self.out.read_text(), "argc=1|reboot\n", label)
            self.assertIn("flip-power-record:", run.stderr, label)               # visible
            record_only = self.run_tool(["flip-power-record", "--stop", "6"], **extra)
            self.assertEqual(record_only.returncode, 1, label)                    # visible as a status too
        # A record file that cannot be opened for writing, and a directory that cannot take a new one.
        if os.geteuid():
            before = len(self.lines())
            os.chmod(self.log, 0o400)
            try:
                self.out.unlink(missing_ok=True)
                run = self.run_tool(["poweroff"], executable=self.bin / "poweroff")
                self.assertEqual(run.returncode, 0); self.assertEqual(self.out.read_text(), "argc=1|poweroff\n")
                self.assertIn("flip-power-record: record file", run.stderr)
                self.assertEqual(self.run_tool(["flip-power-record", "--stop", "0"]).returncode, 1)
            finally:
                os.chmod(self.log, 0o600)
            self.assertEqual(len(self.lines()), before)
            self.log.unlink(); (self.logs / "shutdown-requests.lock").unlink()
            os.chmod(self.logs, 0o500)
            try:
                self.out.unlink(missing_ok=True)
                run = self.run_tool(["halt"], executable=self.bin / "halt")
                self.assertEqual(run.returncode, 0); self.assertEqual(self.out.read_text(), "argc=1|halt\n")
                self.assertIn("flip-power-record:", run.stderr)
            finally:
                os.chmod(self.logs, 0o700)
            self.assertFalse(self.log.exists())

    def test_what_the_faults_leave_in_the_file(self):
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="write-eintr").returncode, 0)
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="write-short").returncode, 0)
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="lock").returncode, 1)   # nothing appended
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="fsync").returncode, 1)   # written, not durable
        self.assertEqual(len(self.lines()), 3)
        for line in self.lines():
            self.assertTrue(LINE.match(line), line)                               # interrupted and short writes were continued
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="write-fail").returncode, 1)
        self.assertEqual(len(self.lines()), 3)
        # A fragment left by a writer that died mid-line does not swallow the next record.
        with open(self.log, "a") as f:
            f.write("v1 time=1 uptime=1 boot=- action=rebo")
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "after-fragment"]).returncode, 0)
        self.assertEqual(self.lines()[-2], "v1 time=1 uptime=1 boot=- action=rebo")
        self.assertEqual(LINE.match(self.lines()[-1]).group(1), "after-fragment")

    def test_symbolic_links_and_non_files_are_not_followed(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.write_text("untouched\n")
        os.symlink(elsewhere, self.log)
        run = self.run_tool(["reboot"], executable=self.bin / "reboot")
        self.assertEqual(run.returncode, 0); self.assertTrue(self.out.exists())    # the command still ran
        self.assertIn("record file", run.stderr)
        self.assertEqual(elsewhere.read_text(), "untouched\n")
        os.unlink(self.log)
        (self.logs / "shutdown-requests.lock").unlink(missing_ok=True)
        os.symlink(elsewhere, self.logs / "shutdown-requests.lock")
        run = self.run_tool(["flip-power-record", "--stop", "6"])
        self.assertEqual(run.returncode, 1); self.assertIn("lock not taken", run.stderr)
        self.assertEqual(elsewhere.read_text(), "untouched\n")
        self.assertEqual(len(self.lines()), 0)                                    # no lock, no record
        os.unlink(self.logs / "shutdown-requests.lock")
        self.log.unlink(missing_ok=True); os.mkdir(self.log)                      # a directory where the file should be
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"]).returncode, 1)
        os.rmdir(self.log); os.mkfifo(self.log)                                   # a FIFO: must not block
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"]).returncode, 1)

    def test_concurrent_requests_are_whole_lines(self):
        count, results = 40, []
        def one(i):
            results.append(self.run_tool(["flip-power-record", "--request", "c%d" % i]).returncode)
        threads = [threading.Thread(target=one, args=(i,)) for i in range(count)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(results, [0] * count)
        actions = sorted(LINE.match(line).group(1) for line in self.lines())
        self.assertEqual(actions, sorted("c%d" % i for i in range(count)))
        # A lock held by someone else for longer than the bounded wait: reported, not recorded, and the wait is short.
        import fcntl, time
        with open(self.logs / "shutdown-requests.lock", "r+") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            started = time.monotonic()
            run = self.run_tool(["reboot"], executable=self.bin / "reboot")
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(run.returncode, 0); self.assertIn("lock not taken", run.stderr)
        self.assertEqual(len(self.lines()), count)

    def test_retention_is_bounded(self):
        for i in range(1500):                                                     # far more than fits
            if self.run_tool(["flip-power-record", "--request", "r%d" % i]).returncode:
                self.fail("record %d failed" % i)
        old = self.logs / "shutdown-requests.log.1"
        self.assertTrue(old.exists())
        self.assertLessEqual(self.log.stat().st_size, 64 * 1024)
        self.assertLessEqual(old.stat().st_size, 64 * 1024)
        self.assertEqual(sorted(p.name for p in self.logs.iterdir()), ["shutdown-requests.lock", "shutdown-requests.log", "shutdown-requests.log.1"])
        kept = [LINE.match(line).group(1) for line in old.read_text().splitlines() + self.lines()]
        self.assertEqual(kept, ["r%d" % i for i in range(1500 - len(kept), 1500)])   # the newest, in order, nothing torn
        self.assertEqual(old.stat().st_mode & 0o777, 0o600)

    def fake_proc(self, processes, uptime="123.45 100.00\n", boot="0f0e0d0c-0b0a-4908-8706-050403020100\n"):
        proc = Path(self.tmp.name) / "proc"
        shutil.rmtree(proc, ignore_errors=True)
        (proc / "sys/kernel/random").mkdir(parents=True)
        (proc / "uptime").write_text(uptime); (proc / "sys/kernel/random/boot_id").write_text(boot)
        for pid, (comm, parent) in processes.items():
            (proc / str(pid)).mkdir()
            (proc / str(pid) / "stat").write_text("%d (%s) S %d 1 1 0 -1 4194304\n" % (pid, comm, parent))
            (proc / str(pid) / "cmdline").write_text("secret-cmdline\0--password=hunter2\0")
            (proc / str(pid) / "environ").write_text("SECRET_ENV=1\0")
        return proc

    def test_ancestry_is_pid_and_name_only_and_bounded(self):
        me = os.getpid()
        proc = self.fake_proc({me: ("flip-ui", 700), 700: ("flip session)x (", 600), 600: ("sshd: owner@pts", 1), 1: ("init", 0)})
        nested = Path(self.tmp.name) / ("fixture-" + "x" * 110)
        nested.mkdir()
        proc = proc.rename(nested / "proc")
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "probe"], FLIP_POWER_PROC=str(proc)).returncode, 0)
        line = self.lines()[-1]
        self.assertEqual(line, "v1 time=%s uptime=123.45 boot=0f0e0d0c-0b0a-4908-8706-050403020100 action=probe runlevel=- "
                               "chain=%d:flip-ui/700:flip_session_x__/600:sshd__owner@pts/1:init" % (line.split()[1][5:], me))
        self.assertNotIn("secret", self.log.read_text()); self.assertNotIn("hunter2", self.log.read_text())
        # A loop, a missing process and a very deep chain all end; the line stays within its bound.
        loop = self.fake_proc({me: ("a", 5), 5: ("b", me)})
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "loop"], FLIP_POWER_PROC=str(loop)).returncode, 0)
        self.assertLessEqual(self.lines()[-1].split("chain=")[1].count("/") + 1, 16)
        deep = {me: ("p", 1000)}
        deep.update({1000 + i: ("abcdefghijklmnop", 1001 + i) for i in range(60)})
        proc = self.fake_proc(deep)
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "deep"], FLIP_POWER_PROC=str(proc)).returncode, 0)
        last = self.lines()[-1]
        self.assertLessEqual(len(last) + 1, 512); self.assertLessEqual(last.split("chain=")[1].count("/") + 1, 16)
        proc = self.fake_proc({me: ("gone-parent", 4242)}, uptime="garbage\n", boot="not a boot id\n")
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "gone"], FLIP_POWER_PROC=str(proc)).returncode, 0)
        self.assertRegex(self.lines()[-1], r"uptime=- boot=- action=gone runlevel=- chain=%d:gone-parent/4242:\?$" % me)

    # ---- review 2026-11-17: five reported defects, each reproduced here first ----
    def test_review_1_an_unreadable_ancestor_at_the_end_of_a_full_chain_stays_in_bounds(self):
        me = os.getpid()
        for parents in range(1, 16):                                               # every fill level up to the boundary
            chain = {me: ("abcdefghijklmnop", 9000000000000000001)}
            for i in range(parents):
                chain[9000000000000000001 + i] = ("abcdefghijklmnop", 9000000000000000002 + i)   # the last parent does not exist
            proc = self.fake_proc(chain)
            run = self.run_tool(["flip-power-record", "--request", "edge"], executable=self.sanitized, FLIP_POWER_PROC=str(proc))
            self.assertEqual(run.returncode, 0, "%d parents: %s" % (parents, run.stderr[-400:]))
            self.assertEqual(run.stderr, "")
            last = self.lines()[-1]
            self.assertLessEqual(len(last) + 1, 512)
            self.assertTrue(LINE.match(last), last)

    def test_review_2_a_record_directory_that_is_a_symbolic_link_is_refused(self):
        elsewhere = Path(self.tmp.name) / "elsewhere-dir"; elsewhere.mkdir()
        link = Path(self.tmp.name) / "logs-link"; os.symlink(elsewhere, link)
        run = self.run_tool(["reboot"], executable=self.bin / "reboot", FLIP_POWER_DIR=str(link), STANDIN_EXIT="4")
        self.assertEqual(run.returncode, 4); self.assertEqual(self.out.read_text(), "argc=1|reboot\n")   # still delegates
        self.assertIn("record directory", run.stderr)
        self.assertEqual(list(elsewhere.iterdir()), [])                              # nothing written through the link
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_DIR=str(link)).returncode, 1)

    def test_review_3_a_failed_rotation_does_not_append_and_is_reported(self):
        blocker = self.logs / "shutdown-requests.log.1"
        blocker.mkdir(); (blocker / "occupied").write_text("x")                      # rename over a non-empty directory fails
        count = 0
        while self.run_tool(["flip-power-record", "--request", "fill"]).returncode == 0:
            count += 1
            self.assertLess(count, 5000)
        self.assertGreater(count, 100)                                             # it did fill up first
        size = self.log.stat().st_size
        self.assertLessEqual(size, 64 * 1024)
        run = self.run_tool(["flip-power-record", "--request", "more"])
        self.assertEqual(run.returncode, 1); self.assertIn("rotate", run.stderr)
        self.assertEqual(self.log.stat().st_size, size)                              # bounded: nothing was appended
        self.out.unlink(missing_ok=True)
        run = self.run_tool(["halt", "-p"], executable=self.bin / "halt", STANDIN_EXIT="9")
        self.assertEqual(run.returncode, 9); self.assertEqual(self.out.read_text(), "argc=2|halt|-p\n")
        self.assertEqual(self.log.stat().st_size, size)

    def test_review_4_without_the_lock_nothing_is_appended(self):
        import fcntl
        self.assertEqual(self.run_tool(["flip-power-record", "--request", "first"]).returncode, 0)
        with open(self.logs / "shutdown-requests.lock", "r+") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            run = self.run_tool(["flip-power-record", "--request", "second"])
            self.assertEqual(run.returncode, 1); self.assertIn("lock", run.stderr)
            self.out.unlink(missing_ok=True)
            wrapped = self.run_tool(["poweroff"], executable=self.bin / "poweroff", STANDIN_EXIT="6")
            self.assertEqual(wrapped.returncode, 6); self.assertEqual(self.out.read_text(), "argc=1|poweroff\n")
        self.assertEqual([LINE.match(line).group(1) for line in self.lines()], ["first"])
        self.assertEqual(self.run_tool(["flip-power-record", "--stop", "6"], FLIP_POWER_FAULT="lock").returncode, 1)
        self.assertEqual(len(self.lines()), 1)

    def test_review_5_a_closed_stderr_pipe_cannot_stop_the_original_command(self):
        for ignored in (False, True):
            self.out.unlink(missing_ok=True)
            reader, writer = os.pipe()
            os.close(reader)                                                       # nobody will ever read the complaint
            def child_setup(ignored=ignored):
                import signal
                signal.signal(signal.SIGPIPE, signal.SIG_IGN if ignored else signal.SIG_DFL)
            try:
                run = subprocess.run(["reboot", "-f"], executable=str(self.bin / "reboot"), stderr=writer, stdout=subprocess.DEVNULL, preexec_fn=child_setup,
                                     env=self.env(FLIP_POWER_DIR=str(self.logs / "absent"), STANDIN_EXIT="11", STANDIN_SIGPIPE="1"), timeout=20)
            finally:
                os.close(writer)
            self.assertEqual(run.returncode, 11, "killed before the original ran" if run.returncode < 0 else "")
            self.assertEqual(self.out.read_text(), "argc=2|reboot|-f\nsigpipe=%s\n" % ("ignored" if ignored else "default"))   # disposition as the caller had it

    def test_a_wrapper_installed_over_its_own_original_fails_once(self):
        os.unlink(self.real / "reboot")
        os.symlink(self.tool, self.real / "reboot")
        run = self.run_tool(["reboot"], executable=self.bin / "reboot")
        self.assertEqual(run.returncode, 127); self.assertIn("original command is this wrapper", run.stderr)
        os.unlink(self.real / "reboot")                                           # and a missing original
        run = self.run_tool(["reboot"], executable=self.bin / "reboot")
        self.assertEqual(run.returncode, 127); self.assertIn("original command", run.stderr)
        self.assertEqual(len(self.lines()), 2)                                    # the requests were recorded all the same

    def test_the_production_build_ignores_every_test_variable(self):
        run = subprocess.run(["flip-power-record", "--bogus"], executable=str(self.production), env=self.env(FLIP_POWER_FAULT="fsync"), capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)
        text = self.production.read_bytes()
        for seam in (b"FLIP_POWER_DIR", b"FLIP_POWER_REAL_DIR", b"FLIP_POWER_PROC", b"FLIP_POWER_FAULT"):
            self.assertNotIn(seam, text)
        self.assertIn(b"/state/logs", text); self.assertIn(b"/usr/lib/flip/power-original", text); self.assertNotIn(b".distrib", text)

    def test_clean_under_the_sanitizers(self):
        for argv in (["flip-power-record", "--stop", "6"], ["flip-power-record", "--request", "s"], ["flip-power-record", "--request", "s"]):
            run = self.run_tool(argv, executable=self.sanitized)
            self.assertEqual(run.returncode, 0, run.stderr); self.assertEqual(run.stderr, "")
        self.assertEqual(self.run_tool(["flip-power-record"], executable=self.sanitized).returncode, 2)

    def test_static_arm_build_under_qemu(self):
        if not self.arm:
            self.skipTest("ARM compiler or qemu-arm not installed")
        shutil.copy(self.arm_standin, self.real / "halt")
        arm_halt = self.bin / "arm" ; arm_halt.mkdir(); shutil.copy(self.arm, arm_halt / "halt")
        run = subprocess.run(["qemu-arm", str(arm_halt / "halt"), "-p"], env=self.env(STANDIN_EXIT="5"), capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 5, run.stderr)
        self.assertEqual(self.out.read_text(), "argc=2|%s|-p\n" % (arm_halt / "halt"))
        self.assertEqual(LINE.match(self.lines()[-1]).group(1), "halt")
        self.assertIn(b"statically linked", subprocess.run(["file", str(self.arm)], capture_output=True).stdout)


if __name__ == "__main__":
    unittest.main()
