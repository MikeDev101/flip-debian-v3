"""flip-camera (the process between the Camera screen and the stock producer), built for the host with its test
seam (-DFLIP_CAMERA_TEST: private paths, stand-in producer, short deadlines). Real processes, sockets and signals.
The rule under test: a shutter the owner has passed on always gets exactly one outcome, whatever happens to the
screen, the owner or the producer; an outcome nobody can be told is left as one private record.
python3 -I -m unittest discover -s tests -p test_camera_owner.py"""
import errno
import fcntl
import os
import signal
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAGIC, READY, FRAME, ACK, SHUTTER, SAVED, CLOSE, ERROR = 0x46434131, 1, 2, 3, 4, 5, 6, 7
FORMAT = "<IIIi256s"
BYTES = 240 * 320 * 4


def alive(pid):
    try: return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1][0] != "Z"
    except OSError: return False


class CameraOwner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-camera-owner-")
        cls.binary = Path(cls.build.name) / "flip-camera"
        subprocess.run(["cc", "-DFLIP_CAMERA_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.binary),
                        str(ROOT / "build/tools/flip-camera.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-camera-run-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); (self.root / "photos").mkdir()
        self.log = self.root / "producer.log"

    def start(self, mode="save", delay=0.0, shot_ms=3000, stop_ms=1500):
        self.gui, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        memory = os.memfd_create("frame", os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC); os.ftruncate(memory, BYTES)
        fcntl.fcntl(memory, fcntl.F_ADD_SEALS, fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
        env = dict(PATH="/usr/bin:/bin", FLIP_CAMERA_TEST_RUN=str(self.root), FLIP_CAMERA_PHOTO_DIR=str(self.root / "photos"),
                   FLIP_CAMERA_TEST_PRODUCER=str(ROOT / "tests/camera_producer_stub.py"), STUB_MODE=mode, STUB_DELAY=str(delay),
                   STUB_LOG=str(self.log), FLIP_CAMERA_TEST_SHOT_MS=str(shot_ms), FLIP_CAMERA_TEST_STOP_MS=str(stop_ms), TZ="UTC")
        self.owner = subprocess.Popen([str(self.binary), str(theirs.fileno()), str(memory)], env=env,
                                      pass_fds=(theirs.fileno(), memory), stdin=subprocess.DEVNULL)
        theirs.close(); os.close(memory)
        self.addCleanup(self.cleanup)
        self.assertEqual(self.receive()[0], READY); self.assertEqual(self.receive()[:2], (FRAME, 1))

    def cleanup(self):
        if self.owner.poll() is None: self.owner.kill(); self.owner.wait()
        pid = self.producer()
        if pid and alive(pid): os.kill(pid, signal.SIGKILL)
        try: self.gui.close()
        except OSError: pass

    def send(self, kind, sequence=0):
        self.gui.send(struct.pack(FORMAT, MAGIC, kind, sequence, 0, b""))

    def receive(self, timeout=6):
        """(type, sequence, status, path) or None at end of file."""
        self.gui.settimeout(timeout); data = self.gui.recv(struct.calcsize(FORMAT))
        if not data: return None
        magic, kind, sequence, status, path = struct.unpack(FORMAT, data); self.assertEqual(magic, MAGIC)
        return kind, sequence, status, path.split(b"\0")[0].decode()

    def outcome(self, timeout=6):
        """The next SAVED, and everything else that came before the end of file."""
        saved, others = [], []
        while True:
            try: message = self.receive(timeout)
            except (ConnectionError, socket.timeout): break
            if message is None: break
            (saved if message[0] == SAVED else others).append(message)
        return saved, others

    def producer(self):
        if not self.log.exists(): return None
        first = self.log.read_text().splitlines()[0].split()
        return int(first[1])

    def commands(self):
        return self.log.read_text().splitlines()[1:]

    def ended(self, code, within=8):
        self.assertEqual(self.owner.wait(timeout=within), code)
        deadline = time.monotonic() + 2
        while alive(self.producer()) and time.monotonic() < deadline: time.sleep(.02)
        self.assertFalse(alive(self.producer()))                               # nothing left running
        self.assertFalse((self.root / "result.tmp").exists())
        self.gui.close()

    def record(self):
        path = self.root / "result"
        return path.read_text() if path.exists() else None

    def photos(self):
        return sorted(p.name for p in (self.root / "photos").iterdir())

    def test_a_shot_is_saved_and_told_and_close_ends_the_session(self):
        self.start(); self.send(SHUTTER, 1)
        kind, sequence, status, path = self.receive()
        self.assertEqual((kind, sequence, status), (SAVED, 1, 0)); self.assertTrue(Path(path).exists())
        self.send(CLOSE); self.ended(0)
        self.assertIsNone(self.record()); self.assertEqual(len(self.photos()), 1)

    def test_close_during_a_save_waits_for_the_outcome_and_still_tells_it(self):
        self.start(delay=.8); self.send(SHUTTER, 1); self.send(CLOSE)
        started = time.monotonic(); saved, _ = self.outcome()
        self.assertEqual([(m[1], m[2]) for m in saved], [(1, 0)])              # exactly one, and it is the real one
        self.assertGreater(time.monotonic() - started, .5)
        self.ended(0); self.assertIsNone(self.record()); self.assertEqual(len(self.photos()), 1)
        self.assertLess(self.commands().index("stored"), len(self.commands()))
        self.assertNotIn("close 0", self.commands()[:self.commands().index("stored")])   # not interrupted

    def test_the_screen_going_away_during_a_save_leaves_the_photo_and_a_record(self):
        self.start(delay=.8); self.send(SHUTTER, 1); time.sleep(.2); self.gui.close()
        self.ended(0); self.assertEqual(len(self.photos()), 1); self.assertEqual(self.record(), "0\n")
        self.assertEqual(oct((self.root / "result").stat().st_mode & 0o777), "0o600")

    def test_a_shutter_sent_just_before_the_screen_died_is_still_taken(self):
        self.start(delay=.3); self.send(SHUTTER, 1); self.gui.close()          # command and hang-up arrive together
        self.ended(0); self.assertEqual(len(self.photos()), 1); self.assertEqual(self.record(), "0\n")

    def test_a_termination_request_during_a_save_lets_it_finish(self):
        self.start(delay=.8); self.send(SHUTTER, 1); time.sleep(.2); self.owner.send_signal(signal.SIGTERM)
        saved, _ = self.outcome()
        self.assertEqual([(m[1], m[2]) for m in saved], [(1, 0)])
        self.ended(0); self.assertIsNone(self.record()); self.assertEqual(len(self.photos()), 1)

    def test_termination_with_the_screen_gone_records_the_outcome(self):
        self.start(delay=.8); self.send(SHUTTER, 1); time.sleep(.2)
        self.gui.close(); self.owner.send_signal(signal.SIGTERM)
        self.ended(0); self.assertEqual(self.record(), "0\n")

    def test_a_failed_save_is_told_as_failed(self):
        self.start(mode="fail", delay=.2); self.send(SHUTTER, 1)
        self.assertEqual(self.receive()[:3], (SAVED, 1, 13))
        self.send(SHUTTER, 2); time.sleep(.05); self.gui.close()
        self.ended(0); self.assertEqual(self.record(), "13\n"); self.assertEqual(self.photos(), [])

    def test_a_producer_that_dies_gives_one_outcome_and_an_error(self):
        self.start(mode="die"); self.send(SHUTTER, 1)
        saved, others = self.outcome()
        self.assertEqual([(m[1], m[2]) for m in saved], [(1, errno.ECHILD)])
        self.assertIn(ERROR, [m[0] for m in others])
        self.ended(1); self.assertIsNone(self.record())

    def test_a_producer_that_dies_with_the_screen_gone_is_recorded(self):
        self.start(mode="die", delay=0); self.gui.send(struct.pack(FORMAT, MAGIC, SHUTTER, 1, 0, b"")); self.gui.close()
        self.ended(1); self.assertEqual(self.record(), f"{errno.ECHILD}\n")

    def test_a_producer_that_never_answers_is_bounded_and_removed(self):
        self.start(mode="stuck", shot_ms=600, stop_ms=500); self.send(SHUTTER, 1)
        started = time.monotonic(); saved, _ = self.outcome()
        self.assertEqual([(m[1], m[2]) for m in saved], [(1, errno.ETIMEDOUT)])
        self.ended(1, within=6)                                                # it ignored TERM: killed after the stop wait
        self.assertLess(time.monotonic() - started, 5); self.assertEqual(self.photos(), [])

    def test_an_outcome_sent_just_before_the_producer_ended_is_the_one_told(self):
        self.start(mode="save-exit", delay=.3); self.send(SHUTTER, 1)
        deadline = time.monotonic() + 3
        while "shutter 1" not in self.commands() and time.monotonic() < deadline: time.sleep(.01)
        self.owner.send_signal(signal.SIGSTOP)                                 # the owner sees everything at once:
        while alive(self.producer()) and time.monotonic() < deadline: time.sleep(.01)   # a frame, the outcome, the exit
        self.assertIn("stored", self.commands()); self.owner.send_signal(signal.SIGCONT)
        saved, _ = self.outcome()
        self.assertEqual([(m[1], m[2]) for m in saved], [(1, 0)])              # not replaced by "it died"
        self.ended(0); self.assertIsNone(self.record())

    def test_without_a_shot_outstanding_everything_ends_at_once_and_nothing_is_recorded(self):
        for how in ("close", "hangup", "term"):
            with self.subTest(how=how):
                self.log.unlink(missing_ok=True); self.start(delay=.5)
                started = time.monotonic()
                if how == "close": self.send(CLOSE)
                elif how == "hangup": self.gui.close()
                else: self.owner.send_signal(signal.SIGTERM)
                self.ended(0); self.assertLess(time.monotonic() - started, 2)
                self.assertIsNone(self.record()); self.assertEqual(self.photos(), [])

    def test_an_earlier_record_is_replaced_not_accumulated(self):
        (self.root / "result").write_text("13\n")
        self.start(delay=.2); self.send(SHUTTER, 1); time.sleep(.05); self.gui.close()
        self.ended(0); self.assertEqual(self.record(), "0\n")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["lock", "photos", "producer.log", "result"])


if __name__ == "__main__":
    unittest.main()
