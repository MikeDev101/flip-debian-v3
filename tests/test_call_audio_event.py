"""Call snapshots and durable history can fail independently."""
from contextlib import redirect_stderr
import fcntl
import io
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "build/rootfs-overlay/usr/local"
EVENT = ROOT / "sbin/flip-call-event"
SNAPSHOT = "/run/flip-modem.sock.calls"
SILENCED = "/run/flip-ui/call-silenced"
LOCK = "/run/lock/flip-call-audio.lock"
RING = ("ring", "/usr/share/flip/ringtones/1.wav")
STATUS = ("status",)


class CallAudioEvent(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.backend_present = True
        self.owner_present = True
        self.audio_result = 0
        self.call_route = 0
        self.history_failure = None
        self.raised_in_open = False
        self.trace = []
        self.path("/proc/123/comm").write_text("flip-rild\n")
        with patch.object(sys, "path", [str(ROOT / "lib/flip"), *sys.path]):
            self.main = runpy.run_path(str(EVENT))["main"]
        self.main.__globals__.update(Path=self.path, open=self.open, audio=self.audio, CallStore=self.history)

    def path(self, name):
        return self.root / name.lstrip("/").replace("/", "-")

    def open(self, name, mode):
        self.assertEqual(name, LOCK)
        return self.path(name).open(mode)

    def audio(self, *args):
        self.trace.append(args)
        return subprocess.CompletedProcess(args, self.audio_result, f"call={self.call_route} output=1\nOK\n")

    def history(self):
        self.trace.append(("open history",))
        if self.history_failure and self.raised_in_open:
            raise self.history_failure
        return self

    def sync(self):
        self.trace.append(("sync history",))
        with self.path(LOCK).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if self.history_failure:
            raise self.history_failure

    def close(self):
        self.trace.append(("close history",))

    def process_lookup(self, args, **kwargs):
        if args[:2] == ["flip-contacts", "screen"]:              # not screened (tests/test_route_to_voicemail.py)
            return subprocess.CompletedProcess(args, 0, "0\n", "")
        if args[:2] == ["flip-contacts", "ringtone"]:            # the caller's own tone
            self.trace.append(("contact tone", args[2]))
            return subprocess.CompletedProcess(args, 0, getattr(self, "contact_tone", "0") + "\n", "")
        self.assertIn(args[-1], ("flip-rild", "flip-audiod"))
        exists = self.backend_present if args[-1] == "flip-rild" else self.owner_present
        return subprocess.CompletedProcess(args, 0 if exists else 1)

    def dispatch(self, snapshot=None):
        if snapshot is not None:
            self.path(SNAPSHOT).write_text(snapshot)
        output = io.StringIO()
        with patch.object(subprocess, "run", side_effect=self.process_lookup), redirect_stderr(output):
            self.main()
        return output.getvalue()

    def test_a_lost_adapter_is_announced_first(self):
        """--radio-lost (the supervisor saw the adapter or its CMUX die): "+FLIPRADIO: lost" goes to the journal (the
        GUI ends the dead call at once), even while the old adapter process is still there; without it, nothing."""
        with patch.object(sys, "argv", ["flip-call-event", "--radio-lost"]):
            self.dispatch()
        journal = self.path("/run/flip-modem.events").read_text()
        self.assertEqual(journal.strip().splitlines()[-1].split(" ", 1)[-1], "+FLIPRADIO: lost")
        self.path("/run/flip-modem.events").unlink(); self.backend_present = False
        with patch.object(sys, "argv", ["flip-call-event"]):
            self.dispatch()                                                  # a hook run: nothing announced
        self.assertFalse(self.path("/run/flip-modem.events").exists())

    def test_ring_precedes_history_and_releases_audio_lock(self):
        error = self.dispatch('123\n+FLIPCALL: 4,1,1,""\n')
        self.assertEqual(self.trace, [STATUS, RING, ("open history",), ("sync history",), ("close history",)])
        self.assertEqual(error, "")

    def test_speech_left_open_is_closed_before_a_ring(self):
        # The previous call's speech (or a failed answer's) is still open when the next call rings: close it,
        # then ring; with no speech open nothing is closed.
        self.call_route = 1
        self.assertEqual(self.dispatch('123\n+FLIPCALL: 4,1,1,""\n'), "")
        self.assertEqual(self.trace[:3], [STATUS, ("call-idle",), RING])
        self.call_route = 0; self.trace.clear()
        self.dispatch('123\n+FLIPCALL: 4,1,1,""\n')
        self.assertEqual(self.trace[:2], [STATUS, RING])

    def test_speech_left_open_on_a_headset_is_closed_before_a_ring(self):
        """Speech left on the headset (call=4) or headphones (call=8) is stale just the same: closed, then the ring."""
        for self.call_route in (4, 8):
            with self.subTest(route=self.call_route):
                self.trace.clear()
                self.assertEqual(self.dispatch('123\n+FLIPCALL: 4,1,1,""\n'), "")
                self.assertEqual(self.trace[:3], [STATUS, ("call-idle",), RING])

    def test_speech_of_a_connected_call_is_never_closed(self):
        self.call_route = 1
        self.assertEqual(self.dispatch('123\n+FLIPCALL: 0,1,1,""\n+FLIPCALL: 5,1,2,""\n'), "")
        self.assertNotIn(("call-idle",), self.trace)

    def test_unwritable_or_locked_history_cannot_suppress_ring(self):
        self.history_failure = sqlite3.OperationalError("fixture fault")
        for self.raised_in_open in (False, True):
            with self.subTest(open=self.raised_in_open):
                self.trace.clear()
                error = self.dispatch('123\n+FLIPCALL: 4,1,1,""\n')
                self.assertEqual(self.trace[:3], [STATUS, RING, ("open history",)])
                self.assertIn("call history event: fixture fault", error)

    def test_idle_releases_call_audio_despite_history_failure(self):
        self.history_failure = OSError("fixture storage unavailable")
        self.path(SILENCED).touch()
        error = self.dispatch("123\n+FLIPCALL: idle\n")
        self.assertEqual(self.trace[0], ("call-idle", "ended"))
        self.assertFalse(self.path(SILENCED).exists())
        self.assertIn("call history event", error)

    def test_history_is_persisted_when_audio_fails(self):
        self.audio_result = 1
        error = self.dispatch('123\n+FLIPCALL: 4,1,1,""\n')
        self.assertIn(("sync history",), self.trace)
        self.assertIn("call audio event: ring playback failed", error)

    def test_outgoing_snapshot_owns_late_speech_setup(self):
        dialing = '123\n+FLIPCALL: 2,0,1,""\n'
        self.assertEqual(self.dispatch(dialing), "")
        self.assertEqual(self.trace[:2], [("status",), ("call", "receiver")])

        self.trace.clear()
        self.call_route = 2
        self.assertEqual(self.dispatch(dialing), "")
        self.assertEqual(self.trace[:2], [("status",), ("open history",)])

        self.trace.clear()
        self.assertEqual(self.dispatch("123\n+FLIPCALL: idle\n"), "")
        self.assertEqual(self.trace[0], ("call-idle", "ended"))

    def test_a_headset_route_is_speech_already_set_up(self):
        """flip-audiod reports a call on the headset as call=4 and on headphones as call=8: a later snapshot
        must not send "call receiver" again (it would re-apply the route on every call event)."""
        for self.call_route in (4, 8):
            with self.subTest(route=self.call_route):
                self.trace.clear()
                self.assertEqual(self.dispatch('123\n+FLIPCALL: 0,0,1,""\n'), "")
                self.assertEqual(self.trace[:2], [("status",), ("open history",)])

    def test_missing_or_invalid_state_does_not_stop_audio_for_live_radio(self):
        for state in (None, "123\n", "bad\n+FLIPCALL: idle\n",
                      "123\n+FLIPCALL: idle\ncorrupt\n", "999\n+FLIPCALL: idle\n"):
            with self.subTest(state=state):
                self.trace.clear()
                self.path(SILENCED).touch()
                self.assertEqual(self.dispatch(state), "")
                self.assertEqual(self.trace, [("open history",), ("sync history",), ("close history",)])
                self.assertTrue(self.path(SILENCED).exists())

    def test_backend_loss_releases_call_audio_only_when_owner_is_present(self):
        self.backend_present = False
        self.assertEqual(self.dispatch(), "")
        self.assertEqual(self.trace[0], ("call-idle", "ended"))
        self.owner_present = False
        self.trace.clear()
        self.assertEqual(self.dispatch(), "")
        self.assertEqual(self.trace[0], ("open history",))

    def test_how_a_call_ended_is_said_by_its_tone(self):
        idle, status = "123\n+FLIPCALL: idle\n", self.path("/run/flip-modem.sock.status")
        vowifi, setting = self.path("/run/flip-device/vowifi"), self.path("/etc/flip/call_end_sound")
        for registration, wifi, switch, said in (("1", None, None, ("ended",)), ("5", None, "1", ("ended",)), ("0", None, None, ("dropped",)),
                                                 ("2", "0", None, ("dropped",)), ("0", "1", None, ("ended",)), ("0", None, "0", ())):
            with self.subTest(registration=registration, wifi=wifi, switch=switch):
                self.trace.clear()
                status.write_text(f"123 1 {registration} 7 99 3\n")
                for path, text in ((vowifi, wifi), (setting, switch)):
                    path.unlink(missing_ok=True)
                    if text is not None:
                        path.write_text(text + "\n")
                self.assertEqual(self.dispatch(idle), "")
                self.assertEqual(self.trace[0], ("call-idle", *said))
        status.write_text("cut"); setting.unlink(); self.trace.clear()
        self.dispatch(idle)
        self.assertEqual(self.trace[0], ("call-idle", "ended"))
        self.trace.clear()
        with patch.object(sys, "argv", ["flip-call-event", "--radio-lost"]):
            self.dispatch(idle)
        self.assertEqual(self.trace[0], ("call-idle", "dropped"))

    def test_an_added_sound_rings_and_a_removed_one_gives_way(self):
        ringing, setting = '123\n+FLIPCALL: 4,1,1,"+15550100100"\n', self.path("/etc/flip/call_sound")
        added = "/var/lib/flip/tones/12.wav"
        setting.write_text("12\n")
        self.path(added).touch()
        self.dispatch(ringing)
        self.assertIn(("ring", str(added)), self.trace)
        self.trace.clear(); self.path(added).unlink()
        self.dispatch(ringing)
        self.assertIn(RING, self.trace)
        self.trace.clear(); setting.write_text("2\n"); self.contact_tone = "12"      # a contact's own, removed: the phone's
        self.dispatch(ringing)
        self.assertIn(("ring", "/usr/share/flip/ringtones/2.wav"), self.trace)
        self.trace.clear(); self.path(added).touch()
        self.dispatch(ringing)
        self.assertIn(("ring", added), self.trace)

    def test_silenced_ringing_keeps_history_without_restarting_ringtone(self):
        self.path(SILENCED).touch()
        self.assertEqual(self.dispatch('123\n+FLIPCALL: 4,1,1,""\n'), "")
        self.assertEqual(self.trace[:2], [STATUS, ("open history",)])

    def test_ringtone_selection_and_quiet_skip(self):
        self.audio_result = 2
        setting = self.path("/etc/flip/call_sound")
        snapshot = '123\n+FLIPCALL: 4,1,1,""\n'
        for value, expected in (("0", None), ("2", "2"), ("3", "3"), ("99", "1"), ("invalid", "1")):
            self.trace.clear()
            setting.write_text(value)
            self.assertEqual(self.dispatch(snapshot), "")
            if expected:
                self.assertEqual(self.trace[:2], [STATUS, ("ring", f"/usr/share/flip/ringtones/{expected}.wav")])
            else:
                self.assertEqual(self.trace[:2], [STATUS, ("open history",)])


    def test_a_contacts_own_ringtone(self):
        self.audio_result = 2
        self.path("/etc/flip/call_sound").write_text("1")
        snapshot = '123\n+FLIPCALL: 4,1,1,"+15550100001"\n'
        for tone, expected in (("2", "2"), ("255", None), ("0", "1"), ("9", "1"), ("junk", "1")):
            self.trace.clear(); self.contact_tone = tone
            self.assertEqual(self.dispatch(snapshot), "")
            self.assertIn(("contact tone", "+15550100001"), self.trace)
            rings = [t for t in self.trace if t[0] == "ring"]
            self.assertEqual(rings, [("ring", f"/usr/share/flip/ringtones/{expected}.wav")] if expected else [])
        self.path("/etc/flip/call_sound").write_text("0")              # the phone's ringtone off:
        self.trace.clear(); self.contact_tone = "3"                    # a contact's own tone still rings (stock)
        self.dispatch(snapshot)
        self.assertIn(("ring", "/usr/share/flip/ringtones/3.wav"), self.trace)
        self.trace.clear()                                             # no number (private): never asked
        self.dispatch('123\n+FLIPCALL: 4,1,1,""\n')
        self.assertFalse([t for t in self.trace if t[0] == "contact tone"])


if __name__ == "__main__":
    unittest.main()
