"""install-power-provenance.py against fixture roots only: the real dpkg-divert on each fixture's own database,
stand-in "original commands", never the host's package data and never a real shutdown command.
python3 -I tools/platform/power-provenance/test_install_power_provenance.py"""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
INSTALLER = HERE / "install-power-provenance.py"
STAND_IN = r'''
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    const char *out = getenv("STANDIN_OUT"); FILE *f = fopen(out, "a"); if (!f) return 99;
    fprintf(f, "%s argc=%d", STANDIN_NAME, argc); for (int i = 0; i < argc; i++) fprintf(f, "|%s", argv[i]); fprintf(f, "\n"); fclose(f);
    return 0;
}
'''
INSTALL_STEPS = ("stage", "divert", "alias", "manifest", "helper", "publish")
ROLLBACK_STEPS = ("restore", "unalias", "clean", "undivert", "unstage")
COMMANDS = {"halt": "halt-v1", "reboot": "halt-v1", "poweroff": "halt-v1", "shutdown": "shutdown-v1"}


@unittest.skipUnless(shutil.which("dpkg-divert") and shutil.which("cc"), "dpkg-divert and a C compiler are needed")
class Installer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-power-install-build-")
        b = Path(cls.build.name)
        cls.wrapper = b / "flip-power-record"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-DFLIP_POWER_TEST", "-o", str(cls.wrapper), str(HERE / "flip-power-record.c")], check=True)
        cls.wrapper2 = b / "flip-power-record-2"
        cls.wrapper2.write_bytes(cls.wrapper.read_bytes() + b"\0next version\0"); os.chmod(cls.wrapper2, 0o755)
        (b / "standin.c").write_text(STAND_IN)
        cls.originals = {}
        for name in ("halt-v1", "shutdown-v1", "halt-v2"):
            cls.originals[name] = b / name
            subprocess.run(["cc", "-O2", '-DSTANDIN_NAME="%s"' % name, "-o", str(cls.originals[name]), str(b / "standin.c")], check=True)
        cls.host_diversions = Path("/var/lib/dpkg/diversions")
        cls.host_before = (cls.host_diversions.stat().st_mtime_ns, cls.host_diversions.read_bytes()) if cls.host_diversions.exists() else None

    @classmethod
    def tearDownClass(cls):
        if cls.host_before is not None:                                           # the host's package data was never touched
            assert (cls.host_diversions.stat().st_mtime_ns, cls.host_diversions.read_bytes()) == cls.host_before
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-power-install-")
        self.root = Path(self.tmp.name) / "root"
        for d in ("usr/sbin", "usr/lib", "var/lib/dpkg", "etc/init.d", "etc/rc0.d", "etc/rc1.d", "etc/rc6.d", "state/logs"):
            (self.root / d).mkdir(parents=True)
        os.symlink("usr/sbin", self.root / "sbin")
        (self.root / "var/lib/dpkg/diversions").write_text("")
        shutil.copy(self.originals["halt-v1"], self.root / "usr/sbin/halt")
        shutil.copy(self.originals["shutdown-v1"], self.root / "usr/sbin/shutdown")
        for name in ("reboot", "poweroff"):
            os.symlink("halt", self.root / "usr/sbin" / name)
        (self.root / "etc/init.d/flip-radio-shutdown").write_text("#!/bin/sh\n")
        for level in ("0", "1", "6"):
            os.symlink("../init.d/flip-radio-shutdown", self.root / ("etc/rc%s.d/K01flip-radio-shutdown" % level))
        self.out = Path(self.tmp.name) / "standin.out"
        self.pristine = self.snapshot()

    def tearDown(self):
        self.tmp.cleanup()

    # ---- helpers ----
    def run_installer(self, action, *extra, binary=None, root=None):
        argv = [sys.executable, "-I", str(INSTALLER), "--root", str(root or self.root)]
        if action == "install":
            argv += ["--binary", str(binary or self.wrapper)]
        return subprocess.run([*argv, *extra, action], capture_output=True, text=True, timeout=60)

    def snapshot(self):
        """Everything in the root that matters: kind, mode, link target, content, and which names share a file."""
        entries, inodes = {}, {}
        for directory, names, files in os.walk(self.root):
            for name in names + files:
                path = Path(directory) / name
                relative = str(path.relative_to(self.root))
                if relative in ("var/lib/dpkg/diversions-old", "usr/lib/flip/.power-provenance.lock") or relative == "state/logs" or relative.startswith("state/logs/"):
                    continue
                info = os.lstat(path)
                if path.is_symlink():
                    entries[relative] = ("link", os.readlink(path))
                elif path.is_dir():
                    if relative == "usr/lib/flip" and set(os.listdir(path)) <= {".power-provenance.lock"}:
                        continue                                                  # only the installer's lock is left
                    entries[relative] = ("dir", info.st_mode & 0o777)
                elif relative == "var/lib/dpkg/diversions":
                    entries[relative] = ("file", path.read_text())                # dpkg rewrites it with its own mode
                else:
                    entries[relative] = ("file", info.st_mode & 0o777, hashlib.sha256(path.read_bytes()).hexdigest())
                    inodes.setdefault((info.st_dev, info.st_ino), []).append(relative)
        entries["<shared>"] = sorted(tuple(sorted(group)) for group in inodes.values() if len(group) > 1)
        return entries

    def call(self, name, via="usr/sbin"):
        """Run a command of the fixture as it would be called; returns the stand-in's line."""
        self.out.unlink(missing_ok=True)
        env = dict(os.environ, STANDIN_OUT=str(self.out), FLIP_POWER_DIR=str(self.root / "state/logs"),
                   FLIP_POWER_REAL_DIR=str(self.root / "usr/lib/flip/power-original"))
        run = subprocess.run([name, "-x"], executable=str(self.root / via / name), env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, "%s: %s" % (name, run.stderr))
        return self.out.read_text()

    def assert_commands_work(self, versions=COMMANDS):
        for name, original in versions.items():
            self.assertEqual(self.call(name), "%s argc=2|%s|-x\n" % (original, name))          # the right original, argv[0] as called

    def journal(self):
        log = self.root / "state/logs/shutdown-requests.log"
        return log.read_text().splitlines() if log.exists() else []

    def diversions(self):
        return subprocess.run(["dpkg-divert", "--root", str(self.root), "--list"], capture_output=True, text=True).stdout.splitlines()

    # ---- the tests ----
    def test_install_gives_wrappers_that_delegate_exactly_and_record(self):
        self.assertEqual(self.run_installer("status").returncode, 1)
        self.assertEqual(self.snapshot(), self.pristine)                          # status changed nothing
        run = self.run_installer("install")
        self.assertEqual(run.returncode, 0, run.stderr)
        status = self.run_installer("status")
        self.assertEqual(status.returncode, 0, status.stdout)
        self.assertFalse(self.out.exists()); self.assertEqual(self.journal(), []) # status ran nothing and recorded nothing
        after = self.snapshot()
        binary = hashlib.sha256(self.wrapper.read_bytes()).hexdigest()
        self.assertEqual(after["usr/sbin/halt"], ("file", 0o755, binary))
        self.assertEqual(after["usr/sbin/shutdown"], ("file", 0o755, binary))
        self.assertEqual(after["usr/sbin/halt.distrib"], self.pristine["usr/sbin/halt"])
        self.assertEqual(after["usr/sbin/shutdown.distrib"], self.pristine["usr/sbin/shutdown"])
        self.assertEqual(after["usr/sbin/reboot"], ("link", "halt")); self.assertEqual(after["usr/sbin/poweroff"], ("link", "halt"))   # stock links kept
        for name, target in (("halt", "halt"), ("reboot", "halt"), ("poweroff", "halt"), ("shutdown", "shutdown")):
            self.assertEqual(after["usr/lib/flip/power-original/" + name], ("link", "../../../sbin/%s.distrib" % target))          # relative
        self.assertEqual(self.diversions(), ["local diversion of /usr/sbin/halt to /usr/sbin/halt.distrib",
                                             "local diversion of /usr/sbin/shutdown to /usr/sbin/shutdown.distrib"])
        self.assert_commands_work()
        self.assertEqual(self.call("reboot", via="sbin"), "halt-v1 argc=2|reboot|-x\n")                                          # through the legacy path too
        actions = [line.split("action=")[1].split()[0] for line in self.journal()]
        self.assertEqual(actions, ["halt", "reboot", "poweroff", "shutdown", "reboot"])
        for line in self.journal():
            self.assertNotIn("-x", line)
        # Again: nothing changes.
        self.assertEqual(self.run_installer("install").returncode, 0)
        self.assertEqual(self.snapshot(), after)

    def test_rollback_restores_the_tree_exactly(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        self.call("reboot")                                                       # something in the journal
        run = self.run_installer("rollback")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.snapshot(), self.pristine)
        self.assertEqual(self.diversions(), [])
        self.assertEqual(len(self.journal()), 1)                                  # the journal stays
        self.assert_commands_work()
        self.assertEqual(self.run_installer("rollback").returncode, 0)            # again: nothing to do
        self.assertEqual(self.snapshot(), self.pristine)

    def test_an_install_interrupted_after_any_step_leaves_working_commands_and_can_be_finished_or_undone(self):
        for step in INSTALL_STEPS:
            for finish in ("install", "rollback"):
                with self.subTest(step=step, then=finish):
                    self.tearDown(); self.setUp()
                    run = self.run_installer("install", "--fail-after", step)
                    self.assertEqual(run.returncode, 1); self.assertIn("injected failure after step " + step, run.stderr)
                    self.assert_commands_work()                                    # no moment without the commands
                    self.assertEqual(self.run_installer(finish).returncode, 0)
                    self.assert_commands_work()
                    if finish == "install":
                        self.assertEqual(self.run_installer("status").returncode, 0)
                    else:
                        self.assertEqual(self.snapshot(), self.pristine)
                        self.assertEqual(self.diversions(), [])

    def test_a_rollback_interrupted_after_any_step_leaves_working_commands_and_can_be_finished_or_reinstalled(self):
        for step in ROLLBACK_STEPS:
            for finish in ("rollback", "install"):
                with self.subTest(step=step, then=finish):
                    self.tearDown(); self.setUp()
                    self.assertEqual(self.run_installer("install").returncode, 0)
                    run = self.run_installer("rollback", "--fail-after", step)
                    self.assertEqual(run.returncode, 1, run.stderr)
                    self.assert_commands_work()
                    done = self.run_installer(finish)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assert_commands_work()
                    if finish == "rollback":
                        self.assertEqual(self.snapshot(), self.pristine)
                    else:
                        self.assertEqual(self.run_installer("status").returncode, 0)

    def refused(self, action="install", words="refused", **arguments):
        before = self.snapshot()
        run = self.run_installer(action, **arguments)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn(words, run.stderr)
        self.assertEqual(self.snapshot(), before)                                 # a refusal changes nothing
        return run

    def test_layouts_that_were_not_inspected_are_refused(self):
        sbin = self.root / "sbin"
        os.unlink(sbin); os.mkdir(sbin); self.refused(words="sbin is not the symbolic link"); os.rmdir(sbin)
        os.symlink("/usr/sbin", sbin); self.refused(words="sbin is not the symbolic link"); os.unlink(sbin); os.symlink("usr/sbin", sbin)
        reboot = self.root / "usr/sbin/reboot"
        os.unlink(reboot); shutil.copy(self.originals["halt-v1"], reboot); self.refused(words="usr/sbin/reboot is not the symbolic link to halt")
        os.unlink(reboot); os.symlink("/usr/sbin/halt", reboot); self.refused(words="usr/sbin/reboot is not the symbolic link to halt")
        os.unlink(reboot); os.symlink("halt", reboot)
        halt = self.root / "usr/sbin/halt"
        os.rename(halt, halt.with_name("kept")); self.refused(words="usr/sbin/halt is not a regular file")
        os.symlink("kept", halt); self.refused(words="usr/sbin/halt is not a regular file"); os.unlink(halt); os.rename(halt.with_name("kept"), halt)
        database = self.root / "var/lib/dpkg/diversions"
        os.rename(database, database.with_name("kept")); self.refused(words="no dpkg diversion database"); os.rename(database.with_name("kept"), database)
        self.assertEqual(self.snapshot(), self.pristine)
        self.assertEqual(self.run_installer("install").returncode, 0)             # and the inspected layout is accepted

    def test_foreign_files_and_diversions_are_refused(self):
        staged = self.root / "usr/sbin/halt.distrib"
        staged.write_bytes(b"somebody else's file"); self.refused(words="neither the original nor a wrapper of ours"); staged.unlink()
        os.symlink("halt", staged); self.refused(words="neither the original nor a wrapper of ours"); staged.unlink()
        other = ["dpkg-divert", "--root", str(self.root), "--package", "other-package", "--no-rename", "--divert", "/usr/sbin/halt.other", "--add", "/usr/sbin/halt"]
        subprocess.run(other, check=True, capture_output=True)
        self.refused(words="already diverted: /usr/sbin/halt.other by other-package")
        self.refused(action="rollback", words="diverted by somebody else")
        subprocess.run(["dpkg-divert", "--root", str(self.root), "--package", "other-package", "--no-rename", "--remove", "/usr/sbin/halt"], check=True, capture_output=True)
        originals = self.root / "usr/lib/flip/power-original"; originals.mkdir(parents=True)
        os.symlink("/bin/true", originals / "reboot"); self.refused(words="power-original/reboot exists and is not our alias"); (originals / "reboot").unlink()
        originals.rmdir()
        helper = self.root / "usr/lib/flip/flip-power-record"; helper.write_bytes(b"x"); self.refused(words="flip-power-record exists and is not ours"); helper.unlink()
        self.refused(words="--binary is not an ELF executable", binary=INSTALLER)
        # After an install: a wrapper replaced by something else is not touched, in either direction.
        self.assertEqual(self.run_installer("install").returncode, 0)
        (self.root / "usr/sbin/halt").write_bytes(b"#!/bin/sh\necho foreign\n")
        self.refused(words="neither the original nor a wrapper of ours")
        self.refused(action="rollback", words="neither the original nor a wrapper of ours")

    def test_nothing_is_reached_through_a_link_out_of_the_root(self):
        outside = Path(self.tmp.name) / "outside"; outside.mkdir()
        shutil.rmtree(self.root / "usr/lib"); os.symlink(outside, self.root / "usr/lib")
        run = self.run_installer("install")
        self.assertEqual(run.returncode, 1); self.assertIn("usr/lib is not a real directory inside the root", run.stderr)
        self.assertEqual(list(outside.iterdir()), [])
        os.unlink(self.root / "usr/lib"); (self.root / "usr/lib").mkdir()
        (self.root / "usr/lib/flip").mkdir(); os.symlink(outside, self.root / "usr/lib/flip/power-original")
        (outside / ".wrapper-sha256").write_text(hashlib.sha256(self.wrapper.read_bytes()).hexdigest() + "\n")   # must not be believed
        before = self.snapshot()
        for action in ("install", "rollback", "status"):
            run = self.run_installer(action)
            self.assertEqual(run.returncode, 1); self.assertIn("power-original is not a real directory inside the root", run.stderr)
            self.assertEqual(self.snapshot(), before); self.assertEqual(self.diversions(), [])    # refused before anything changed
        self.assertEqual([entry.name for entry in outside.iterdir()], [".wrapper-sha256"]); (outside / ".wrapper-sha256").unlink()
        os.unlink(self.root / "usr/lib/flip/power-original")
        shutil.rmtree(self.root / "usr/sbin"); os.symlink(outside, self.root / "usr/sbin")
        self.assertEqual(self.run_installer("install").returncode, 1); self.assertEqual(list(outside.iterdir()), [])
        # The root itself: "/" is refused without the explicit switch, and a missing --root is a usage error.
        run = self.run_installer("status", root="/")
        self.assertEqual(run.returncode, 1); self.assertIn("--root / needs --allow-live-root", run.stderr)
        self.assertEqual(subprocess.run([sys.executable, "-I", str(INSTALLER), "status"], capture_output=True).returncode, 2)
        self.assertEqual(subprocess.run([sys.executable, "-I", str(INSTALLER), "--root", str(self.root), "install"], capture_output=True).returncode, 2)

    def test_staging_files_of_a_killed_run_do_not_block_or_survive(self):
        leftovers = [self.root / "usr/sbin/.halt.flip-new", self.root / "usr/sbin/.shutdown.flip-new"]
        for leftover in leftovers:
            leftover.write_bytes(b"half written")
        self.assertEqual(self.run_installer("install").returncode, 0)
        self.assertEqual(self.run_installer("status").returncode, 0); self.assert_commands_work()
        for leftover in leftovers:
            self.assertFalse(leftover.exists())
        for leftover in leftovers + [self.root / "usr/lib/flip/.flip-power-record.flip-new"]:
            leftover.write_bytes(b"half written")
        self.assertEqual(self.run_installer("rollback").returncode, 0)
        self.assertEqual(self.snapshot(), self.pristine)

    # ---- a short write must never publish a truncated file ----
    WRITTEN = ("usr/lib/flip/power-original/.wrapper-sha256", "usr/lib/flip/flip-power-record", "usr/sbin/halt", "usr/sbin/shutdown")

    def assert_published_files_are_whole(self):
        """Whatever is at a published path is the complete payload, never a part of it."""
        now, whole = self.snapshot(), hashlib.sha256(self.wrapper.read_bytes()).hexdigest()
        for path in ("usr/sbin/halt", "usr/sbin/shutdown"):
            self.assertIn(now[path], (self.pristine[path], ("file", 0o755, whole)), path)
        if "usr/lib/flip/flip-power-record" in now:
            self.assertEqual(now["usr/lib/flip/flip-power-record"], ("file", 0o755, whole))
        self.assertFalse([name for name in now if name.endswith(".flip-new")], "staging file left behind")

    def test_short_and_interrupted_writes_are_continued_until_the_file_is_whole(self):
        for fault in ("write-short", "write-interrupted"):
            with self.subTest(fault=fault):
                self.tearDown(); self.setUp()
                run = self.run_installer("install", "--fault", fault)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assert_published_files_are_whole()
                self.assertEqual(self.snapshot()["usr/sbin/halt"], ("file", 0o755, hashlib.sha256(self.wrapper.read_bytes()).hexdigest()))
                self.assertEqual(self.run_installer("status").returncode, 0)
                self.assert_commands_work()
                self.assertEqual(self.run_installer("rollback").returncode, 0); self.assertEqual(self.snapshot(), self.pristine)

    def test_a_write_that_fails_part_way_publishes_nothing_and_stays_recoverable(self):
        for fault in ("write-partial-error", "write-zero", "write-lost", "sync-file"):   # write-lost: only the read-back can notice
            for path in self.WRITTEN:
                for finish in ("install", "rollback"):
                    with self.subTest(fault=fault, path=path, then=finish):
                        self.tearDown(); self.setUp()
                        run = self.run_installer("install", "--fault", fault, "--fault-path", path)
                        self.assertEqual(run.returncode, 1, run.stdout); self.assertIn("failed:", run.stderr)
                        self.assert_published_files_are_whole()
                        self.assertEqual(self.snapshot().get(path), self.pristine.get(path))  # absent as before, or byte-identical; and callable:
                        self.assert_commands_work()
                        done = self.run_installer(finish)
                        self.assertEqual(done.returncode, 0, done.stderr)
                        self.assert_commands_work()
                        if finish == "install":
                            self.assertEqual(self.run_installer("status").returncode, 0)
                        else:
                            self.assertEqual(self.snapshot(), self.pristine)

    def test_a_failed_write_of_a_new_wrapper_version_keeps_the_old_one_working(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        before = self.snapshot()
        for fault in ("write-partial-error", "write-zero"):
            run = self.run_installer("install", "--fault", fault, "--fault-path", "usr/sbin/shutdown", binary=self.wrapper2)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(self.snapshot()["usr/sbin/shutdown"], before["usr/sbin/shutdown"])
            self.assertEqual(self.run_installer("status").returncode, 0)          # both versions are in the manifest: still ours
            self.assert_commands_work()
        self.assertEqual(self.run_installer("rollback").returncode, 0); self.assertEqual(self.snapshot(), self.pristine)

    def test_a_failed_directory_sync_after_publication_is_reported_as_uncertain_and_can_be_resumed(self):
        for path in ("usr/sbin/halt", "usr/lib/flip/flip-power-record"):
            for finish in ("install", "rollback"):
                with self.subTest(path=path, then=finish):
                    self.tearDown(); self.setUp()
                    run = self.run_installer("install", "--fault", "sync-dir", "--fault-path", path)
                    self.assertEqual(run.returncode, 1)
                    self.assertIn("%s was published but its directory could not be synced" % path, run.stderr)
                    self.assertEqual(self.snapshot()[path], ("file", 0o755, hashlib.sha256(self.wrapper.read_bytes()).hexdigest()))   # whole, in place
                    self.assert_published_files_are_whole(); self.assert_commands_work()
                    again = self.run_installer("install", "--fault", "sync-dir", "--fault-path", path)
                    self.assertEqual(again.returncode, 1); self.assertIn("uncertain:", again.stderr)   # a rerun really syncs again; it does not just see the file
                    self.assertEqual(self.run_installer(finish).returncode, 0)
                    self.assert_commands_work()
                    self.assertEqual(self.run_installer("status").returncode, 0 if finish == "install" else 1)

    def test_one_run_at_a_time(self):
        self.assertEqual(self.run_installer("install").returncode, 0)             # the installer makes its own lock file
        self.assertEqual(os.stat(self.root / "usr/lib/flip/.power-provenance.lock").st_mode & 0o777, 0o600)
        self.assertEqual(self.run_installer("rollback").returncode, 0)
        with open(self.root / "usr/lib/flip/.power-provenance.lock", "r+") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            run = self.run_installer("install")
            self.assertEqual(run.returncode, 1); self.assertIn("another installer run holds the lock", run.stderr)
            self.assertEqual(self.run_installer("rollback").returncode, 1)
            self.assertEqual(self.snapshot(), self.pristine)
        self.assertEqual(self.run_installer("install").returncode, 0)

    def test_a_new_wrapper_version_and_a_package_upgrade_of_the_original(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        # The package ships a new halt: with the diversion in place dpkg writes it to halt.distrib.
        staged = self.root / "usr/sbin/halt.distrib"
        shutil.copy(self.originals["halt-v2"], staged.with_name("halt.distrib.dpkg-new")); os.rename(staged.with_name("halt.distrib.dpkg-new"), staged)
        upgraded = dict(COMMANDS, halt="halt-v2", reboot="halt-v2", poweroff="halt-v2")
        self.assert_commands_work(upgraded)                                        # the wrapper follows without any reinstall
        self.assertEqual(self.run_installer("status").returncode, 0)
        # A new version of the wrapper itself.
        run = self.run_installer("install", binary=self.wrapper2)
        self.assertEqual(run.returncode, 0, run.stderr)
        new = hashlib.sha256(self.wrapper2.read_bytes()).hexdigest()
        self.assertEqual(self.snapshot()["usr/sbin/halt"][2], new); self.assertEqual(self.snapshot()["usr/sbin/shutdown"][2], new)
        self.assertEqual(self.snapshot()["usr/lib/flip/flip-power-record"][2], new)
        self.assert_commands_work(upgraded)
        self.assertEqual(self.run_installer("status").returncode, 0)
        # Rollback gives back the NEW original, not the one that was there at install time.
        self.assertEqual(self.run_installer("rollback").returncode, 0)
        self.assertEqual(self.snapshot()["usr/sbin/halt"][2], hashlib.sha256(self.originals["halt-v2"].read_bytes()).hexdigest())
        self.assertNotIn("usr/sbin/halt.distrib", self.snapshot())
        self.assert_commands_work(upgraded)


    def test_the_installer_owns_no_stop_script_and_says_so(self):
        """Stop recording belongs to the device's existing shutdown client; this tool neither installs nor checks it."""
        etc_before = {name: value for name, value in self.pristine.items() if name.startswith("etc")}
        self.assertTrue(etc_before)                                               # the fixture has the device's own stop script and links
        for action in ("install", "status", "rollback"):
            run = self.run_installer(action)
            self.assertEqual({name: value for name, value in self.snapshot().items() if name.startswith("etc")}, etc_before, action)
            if action == "status":
                self.assertEqual(run.returncode, 0)
                self.assertEqual(run.stdout.splitlines()[-2:], ["request wrappers installed", "stop recording: not part of this tool, not checked"])
        shutil.rmtree(self.root / "etc")                                          # and it needs nothing there
        self.assertEqual(self.run_installer("install").returncode, 0); self.assertEqual(self.run_installer("status").returncode, 0)
        self.assert_commands_work()
        # The helper it does install records a stop when a caller asks, at its fixed path.
        helper = self.root / "usr/lib/flip/flip-power-record"
        run = subprocess.run([str(helper), "--stop", "6"], env=dict(os.environ, FLIP_POWER_DIR=str(self.root / "state/logs")), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("action=stop runlevel=6", self.journal()[-1])

    def test_status_notices_a_missing_piece(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        os.unlink(self.root / "usr/lib/flip/power-original/poweroff")
        status = self.run_installer("status")
        self.assertEqual(status.returncode, 1); self.assertIn("power-original/poweroff: missing or wrong", status.stdout)
        self.assertIn("request wrappers not (completely) installed", status.stdout)
        self.assertEqual(self.run_installer("install").returncode, 0)             # the installer repairs what is ours
        self.assertEqual(self.run_installer("status").returncode, 0)
        os.unlink(self.root / "usr/lib/flip/flip-power-record")
        self.assertEqual(self.run_installer("status").returncode, 1)


if __name__ == "__main__":
    unittest.main()
