#!/usr/bin/python3 -B
"""Log bounds: every journal and log the OS writes is bounded, rotated, private, and a
rotation loses no event. Host only, synthetic data; real code: build/tools/flip-journal.h, flip-rild.c,
flip-modemd.c, android-logs.h, build/gui/apps.c (via run-ui-rotation.sh), call_store.py, message_store.py,
flip_journal.py, bounded-log.sh and the scripts that use it.

    python3 -B tools/acceptance/log-bounds/test_log_bounds.py [-k NAME]
"""
import errno
import os
from pathlib import Path
import pty
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
OVERLAY = ROOT / "build/rootfs-overlay"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(ROOT / "tools/telephony"))
import flip_journal                      # noqa: E402
from call_store import CallStore         # noqa: E402
from radio_fixture import wait_for_listener  # noqa: E402

SMALL = 6144                              # the journal bound used by these tests (production: 256 KiB)
SANITIZE = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-g", "-O1"]


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class Build:
    directory = tempfile.TemporaryDirectory(prefix="log-bounds-build-")

    @classmethod
    def binary(cls, name, *arguments):
        target = Path(cls.directory.name) / name
        if not target.exists():
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-o", str(target), *arguments], check=True)
        return target


def journal_writer():
    return Build.binary("journal", *SANITIZE, f"-DFLIP_JOURNAL_LIMIT={SMALL}", str(HERE / "test_journal.c"))


class Journal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="log-bounds-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.path = self.dir / "events"
        self.limit = flip_journal.LIMIT
        flip_journal.LIMIT = SMALL
        self.addCleanup(setattr, flip_journal, "LIMIT", self.limit)

    def test_c_writer_rotation_privacy_crash_and_races(self):
        """flip-journal.h itself (ASan+UBSan): bound, 0640, power cut between rename and record, links and FIFOs
        refused, long lines whole, 8 concurrent writers x 40 rounds with exactly one rotation each."""
        result = subprocess.run([journal_writer(), str(self.dir)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"^\d+ checks, 0 failed\n$")

    def test_c_and_python_writers_share_one_protocol(self):
        """The radio adapter (C) and the message store (Python) write the same journal concurrently: one rotation,
        every record once, both files within the bound and private."""
        writer = journal_writer()
        while not self.path.exists() or self.path.stat().st_size < SMALL - 64:
            flip_journal.append(str(self.path), "fill 0")
        children = [subprocess.Popen([writer, "append", str(self.path), f"c{n}", "40"]) for n in range(3)]

        def python(tag):
            for i in range(40):
                flip_journal.append(str(self.path), f"{tag} {i}")
        threads = [threading.Thread(target=python, args=(f"p{n}",)) for n in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for child in children:
            self.assertEqual(child.wait(timeout=30), 0)
        lines = (Path(f"{self.path}.1").read_text() + self.path.read_text()).splitlines()
        counted = {}
        for line in lines:
            self.assertRegex(line, r"^\d+ (fill 0|[cp][0-2] \d+)$")
            if not line.endswith("fill 0"):
                counted[line.split(" ", 1)[1]] = counted.get(line.split(" ", 1)[1], 0) + 1
        self.assertEqual(sorted(counted.values()), [1] * 240)
        for path in (self.path, Path(f"{self.path}.1")):
            self.assertLessEqual(path.stat().st_size, SMALL)
            self.assertEqual(mode(path), 0o640)

    def test_python_writer_keeps_a_hint_whole_after_a_broken_record(self):
        """A record a failed writer left without its end is closed as a damaged line (NUL + newline, dropped by
        every reader) and the hint is its own line."""
        self.path.write_text("123 +FLIPCALL: 4,1,1,\"+1555")      # cut short
        os.chmod(self.path, 0o644)                              # an old journal made under umask 022
        flip_journal.append(str(self.path), "+FLIPSMS: received", separate=True)
        damaged, last = self.path.read_bytes().split(b"\n")[-3:-1]
        self.assertEqual(damaged, b'123 +FLIPCALL: 4,1,1,"+1555\0')
        self.assertRegex(last, rb"^\d+ \+FLIPSMS: received$")
        self.assertEqual(mode(self.path), 0o640)

    def test_python_writer_retires_a_full_legacy_journal_private(self):
        self.path.write_bytes(b"123 legacy line\n" * (SMALL // 16))
        os.chmod(self.path, 0o644)
        flip_journal.append(str(self.path), "after the full legacy journal")
        self.assertEqual((mode(f"{self.path}.1"), mode(self.path)), (0o640, 0o640))
        self.assertEqual(Path(f"{self.path}.1").stat().st_size, SMALL)

    def test_python_writer_without_the_lock_writes_nothing(self):
        self.path.write_text("123 earlier\n")
        with mock.patch.object(flip_journal.fcntl, "flock", side_effect=OSError(errno.EIO, "synthetic")):
            with self.assertRaises(OSError):
                flip_journal.append(str(self.path), "without the lock")
        self.assertEqual(self.path.read_text(), "123 earlier\n")

    def test_a_failed_python_write_never_costs_the_next_call_record(self):
        """A Python write that stops short and then fails raises and leaves its prefix; the radio adapter's next
        records (C) are whole and reach call history, and so is the next Python record."""
        real = os.write
        calls = []

        def short_then_full(fd, data):
            calls.append(len(data))
            if len(calls) == 1:
                return real(fd, data[:12])
            raise OSError(errno.ENOSPC, "synthetic")
        flip_journal.append(str(self.path), "+FLIPRADIO: stock backend ready")
        with mock.patch.object(flip_journal.os, "write", side_effect=short_then_full):
            with self.assertRaises(OSError):
                flip_journal.append(str(self.path), "+FLIPSMS: received")
        self.assertEqual(len(calls), 2)
        writer = journal_writer()
        for event in ('+FLIPCALL: 4,1,1,"+15550100104"', "+FLIPCALL: idle"):
            subprocess.run([writer, "record", str(self.path), event], check=True)
        flip_journal.append(str(self.path), "+FLIPSMS: received")
        lines = self.path.read_bytes().split(b"\n")
        self.assertEqual((len(lines[1]), lines[1][-1:]), (13, b"\0"))        # the 12-byte prefix, ended as damaged
        self.assertEqual([line.split(b" ", 1)[1] for line in lines[2:-1]] + lines[-1:],
                         [b'+FLIPCALL: 4,1,1,"+15550100104"', b"+FLIPCALL: idle", b"+FLIPSMS: received", b""])
        store = CallStore(root=self.dir / "lib", boot="test-boot")
        self.addCleanup(store.close)
        store.sync(str(self.path))
        [call] = store.list()
        self.assertEqual((call["peer"], call["status"]), ("+15550100104", "Missed"))


class CallHistoryAcrossRotation(unittest.TestCase):
    """call_store.py remembers (boot, device, inode, offset). A rotation used to look like a lost journal: the
    call in progress was closed as Interrupted and the records left unread in the retired journal were lost."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="log-bounds-calls-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.events = self.dir / "events"
        self.limit = flip_journal.LIMIT
        flip_journal.LIMIT = SMALL
        self.addCleanup(setattr, flip_journal, "LIMIT", self.limit)

    def store(self):
        store = CallStore(root=self.dir / "lib", boot="test-boot")
        self.addCleanup(store.close)
        return store

    def rotate(self):
        retired = Path(f"{self.events}.1")
        before = retired.stat().st_ino if retired.exists() else None
        while not retired.exists() or retired.stat().st_ino == before:
            flip_journal.append(str(self.events), "+FLIPRADIO: filler")

    def test_unread_records_of_the_retired_journal_complete_the_call(self):
        store = self.store()
        flip_journal.append(str(self.events), '+FLIPCALL: 4,1,1,"+15550100101"')
        store.sync(str(self.events))
        flip_journal.append(str(self.events), '+FLIPCALL: 0,1,1,"+15550100101"')    # answered: left unread
        self.rotate()
        flip_journal.append(str(self.events), "+FLIPCALL: idle")
        store.sync(str(self.events))
        [call] = store.list()
        self.assertEqual((call["status"], call["peer"]), ("Received", "+15550100101"))
        self.assertIsNotNone(call["connected"])

    def test_a_call_survives_a_rotation_with_nothing_unread(self):
        store = self.store()
        flip_journal.append(str(self.events), '+FLIPCALL: 0,0,1,"+15550100102"')
        store.sync(str(self.events))
        self.rotate()
        store.sync(str(self.events))
        flip_journal.append(str(self.events), "+FLIPCALL: idle")
        store.sync(str(self.events))
        [call] = store.list()
        self.assertEqual(call["status"], "Outgoing")

    def test_a_journal_that_is_gone_still_interrupts(self):
        """Two rotations between reads (or a reboot): the old records are gone; the open call is closed as
        Interrupted, as before, never left open."""
        store = self.store()
        flip_journal.append(str(self.events), '+FLIPCALL: 0,0,1,"+15550100103"')
        store.sync(str(self.events))
        self.rotate()
        self.rotate()
        store.sync(str(self.events))
        [call] = store.list()
        self.assertEqual(call["status"], "Interrupted")


class MessageHint(unittest.TestCase):
    def test_message_store_hint_uses_the_bounded_journal(self):
        source = (LIB / "message_store.py").read_text()
        body = source[source.index("def notify_pending"):source.index("def list(")]
        self.assertIn("flip_journal.append(events, '+FLIPSMS: received', separate=True)", body)
        self.assertNotIn("os.open(", body)


class Radio(unittest.TestCase):
    """The real adapter (host build): its journal and call snapshot are private even under umask 022."""

    def test_journal_and_call_snapshot_are_private(self):
        binary = Build.binary("rild", "-DFLIP_RILD_HOST_TEST", "-O2", "-pthread", str(ROOT / "build/tools/flip-rild.c"),
                              str(ROOT / "tools/telephony/signal/signal_level.c"),
                              str(ROOT / "tools/telephony/signal/data_registration.c"), str(ROOT / "tools/telephony/sar/wifi_sar.c"))
        with tempfile.TemporaryDirectory(prefix="log-bounds-rild-") as directory:
            path = Path(directory) / "radio.sock"
            env = dict(os.environ, FLIP_MODEM_SOCK=str(path), FLIP_SMS_INBOX=f"{directory}/inbox",
                       FLIP_RADIO_SHUTDOWN_MARKER=f"{directory}/off")
            process = subprocess.Popen([binary], env=env, preexec_fn=lambda: os.umask(0o022))
            try:
                wait_for_listener(process, path)
                for command in (b"ATD123;\n", b"AT+CLCC\n"):
                    with socket.socket(socket.AF_UNIX) as s:
                        s.settimeout(5); s.connect(str(path)); s.sendall(command); s.shutdown(socket.SHUT_WR)
                        while s.recv(4096):
                            pass
                calls, events = Path(f"{path}.calls"), Path(f"{path}.events")
                self.assertIn('+FLIPCALL: 2,0,1,"123"', calls.read_text())
                self.assertIn('+FLIPCALL: 2,0,1,"123"', events.read_text())
                self.assertEqual((mode(calls), mode(events)), (0o640, 0o640))
            finally:
                process.terminate()
                process.wait(timeout=5)


class ModemFrontend(unittest.TestCase):
    """flip-modemd (bootstrap frontend) journals URCs: never the PDU line of a delivered SMS (numbers and text)."""

    def test_sms_pdu_is_not_journaled_and_journal_is_private(self):
        binary = Build.binary("modemd", "-DFLIP_MODEMD_HOST_TEST", "-O2", str(ROOT / "build/tools/flip-modemd.c"))
        with tempfile.TemporaryDirectory(prefix="log-bounds-modemd-") as directory:
            events = Path(directory) / "events"
            master, slave = pty.openpty()
            env = dict(os.environ, FLIP_MODEM_EVENTS=str(events))
            process = subprocess.Popen([binary, os.ttyname(slave), f"{directory}/modem.sock"], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       preexec_fn=lambda: os.umask(0o022))
            try:
                deadline = time.monotonic() + 5
                while not Path(f"{directory}/modem.sock").exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                pdu = b"0791448720003023240DD0E474D81C0EBB010000111011315214000BE474D81C0EBB5DE3771B"
                os.write(master, b"+CMT: ,33\r\n" + pdu + b"\r\nRING\r\n+CLIP: \"+15550100105\",145\r\n")
                deadline = time.monotonic() + 5
                while "+CLIP" not in (events.read_text() if events.exists() else ""):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                text = events.read_text()
                self.assertIn("+CMT: ,33", text)
                self.assertNotIn(pdu.decode(), text)
                self.assertIn("RING", text)
                self.assertEqual(mode(events), 0o640)
            finally:
                process.terminate()
                process.wait(timeout=5)
                os.close(master); os.close(slave)


class VendorCollector(unittest.TestCase):
    def test_power_cut_staging_file_is_swept_at_start(self):
        """A power cut inside the collector's rotation leaves "<log>.XXXXXX" (and maybe no "<log>"): the next start
        removes the staging file, recreates the log, and leaves "<log>.1" and other names alone."""
        binary = Build.binary("shim", "-Os", str(ROOT / "build/tools/android-shim.c"))
        with tempfile.TemporaryDirectory(prefix="log-bounds-shim-") as directory:
            logs = Path(directory) / "log"; logs.mkdir()
            sockets = Path(directory) / "sockets"; sockets.mkdir()
            props = Path(directory) / "props"; props.write_text("")
            (logs / "vendor.log.1").write_text("previous\n")
            (logs / "vendor.log.Ab12Cd").write_text("")
            (logs / "vendor.log.keep").write_text("other\n")
            (logs / "vendor.log.Ab12Cd7").write_text("seven letters\n")
            process = subprocess.Popen([binary, "--log-file", str(logs / "vendor.log"), str(sockets), str(props)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 5
                while not (sockets / "property_service").exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                self.assertEqual(sorted(p.name for p in logs.iterdir()),
                                 ["vendor.log", "vendor.log.1", "vendor.log.Ab12Cd7", "vendor.log.keep"])
                self.assertEqual(mode(logs / "vendor.log"), 0o600)
            finally:
                process.terminate()
                process.wait(timeout=5)


class ShellRules(unittest.TestCase):
    LIBRARY = LIB / "bounded-log.sh"

    def sh(self, script, **env):
        return subprocess.run(["sh", "-c", f'. "{self.LIBRARY}"\n{script}'], capture_output=True, text=True,
                              env=dict(os.environ, **env), timeout=20)

    def test_bounded_log_rotates_before_appending_and_is_private(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "x.log"
            log.write_text("a" * 100); os.chmod(log, 0o644)
            Path(f"{log}.1").write_text("older\n")
            result = self.sh(f'umask 022; bounded_log "{log}" 100 && echo new >> "{log}"')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((log.read_text(), Path(f"{log}.1").read_text()), ("new\n", "a" * 100))
            self.assertEqual((mode(log), mode(f"{log}.1") & 0o077 == 0o044), (0o600, True))
            result = self.sh(f'bounded_log "{log}" 100 && echo more >> "{log}"')
            self.assertEqual(log.read_text(), "new\nmore\n")                # under the bound: appended
            self.assertEqual(Path(f"{log}.1").read_text(), "a" * 100)
            self.sh(f'bounded_log "{directory}/fresh.log"')
            self.assertEqual(mode(f"{directory}/fresh.log"), 0o600)

    def test_logged_runs_the_daemon_under_the_collector_with_its_own_pid(self):
        with tempfile.TemporaryDirectory() as directory:
            shim = Path(directory) / "shim"
            shim.write_text('#!/bin/sh\n[ "$1" = --log-exec ] || exit 9\nshift\necho "via collector" > "$OUT"\n'
                            'exec "$@"\n')
            shim.chmod(0o755)
            out = Path(directory) / "out"
            result = self.sh('logged sh -c \'echo $$ > "$PIDS"\' &\necho $! > "$EXPECT"; wait',
                             FLIP_LOG_SHIM=str(shim), OUT=str(out), PIDS=f"{directory}/pid", EXPECT=f"{directory}/expect")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(out.read_text(), "via collector\n")
            self.assertEqual(Path(f"{directory}/pid").read_text(), Path(f"{directory}/expect").read_text())
            result = self.sh('logged sh -c \'echo ran > "$OUT"; echo noise; echo noise >&2\' &\nwait',
                             FLIP_LOG_SHIM=f"{directory}/absent", OUT=str(out))
            self.assertEqual(out.read_text(), "ran\n")                     # no collector: it runs...
            self.assertEqual((result.stdout, result.stderr), ("", ""))    # ...never on the caller's pipe

    def scripts(self):
        for path in sorted(OVERLAY.rglob("*")):
            if path.is_file() and not path.suffix in (".py", ".tsv", ".wav", ".png", ".json", ".conf") and \
                    path.read_bytes()[:2] == b"#!" and b"python" not in path.read_bytes().split(b"\n", 1)[0]:
                yield path

    def test_no_script_appends_to_a_log_without_a_bound(self):
        """Static rule over every overlay shell script: an append (>>) to a log is preceded by bounded_log on the
        same name in that script, nothing resident appends to a file (>> ... &), and `logged` only starts
        background programs. The radio shutdown audit is the one other bounded writer: it rewrites its file once
        per shutdown after keeping the previous one."""
        problems = []
        for path in self.scripts():
            text = path.read_text(errors="replace")
            name = path.relative_to(OVERLAY)
            for number, line in enumerate(text.splitlines(), 1):
                code = line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""
                for target in re.findall(r'>>\s*("?[^\s;&|)]+"?)', code):
                    bare = target.strip('"')
                    if not re.search(r"(?i)log\b|\.log|/var/log|/state/logs", bare):
                        continue
                    if str(name) == "etc/init.d/flip-radio-shutdown" and bare == "/var/log/flip-radio-shutdown.log":
                        continue
                    if not re.search(r"bounded_log\s+" + re.escape(target), text):
                        problems.append(f"{name}:{number}: unbounded append to {bare}")
                    if re.search(r">>.*&\s*$", code):
                        problems.append(f"{name}:{number}: resident writer appends to {bare}")
                if re.search(r"(^|[;&|]\s*|\|\|\s*)logged\s", code) and not re.search(r"&\s*$", code):
                    problems.append(f"{name}:{number}: logged without &")
        self.assertEqual(problems, [])


class GuiReader(unittest.TestCase):
    @unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM toolchain")
    def test_ui_reader_hands_on_the_retired_journal_once(self):
        result = subprocess.run([str(HERE / "run-ui-rotation.sh")], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
        self.assertIn("retired records handed on once; damaged prefixes dropped", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
