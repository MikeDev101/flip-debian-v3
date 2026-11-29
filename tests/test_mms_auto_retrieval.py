"""Incoming MMS are retrieved automatically and announced when that ends (stock DownloadManager,
pref_key_mms_auto_retrieval, on by default; it notifies after the retrieval, with the content).

- message_store.notify_pending(arrived_mms=[...]) hands the batch's new incoming MMS to the caller and leaves them out
  of the hint; without the list every message is announced, as before.
- flip-sms-event starts `flip-mms download ID --announce` for each, in its own session; one that cannot start is
  announced by the hook itself.
- flip-mms download --announce announces whatever happens; a message already retrieved is never fetched again.
- flip-message: a received MMS with no text of its own ("[MMS]") previews as "Picture message" in the conversation
  list and the heads-up.
A private store and events file stand in for the phone's."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
sys.path.insert(0, str(LIB))
from message_store import MessageStore          # noqa: E402

SMS_EVENT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-sms-event"
FLIP_MMS = ROOT / "tools/telephony/mms/flip-mms"
FLIP_MESSAGE = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-message"
RECEIVED = "+FLIPSMS: received"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "store"
        self.events = Path(self.tmp.name) / "events"
        self.store = MessageStore(self.root)
        self.addCleanup(self.store.close)

    def arrive(self, ident, kind, body, peer="+15550001111"):
        """A complete new incoming message, as ingest leaves it: its row and its outbox entry."""
        with self.store.db:
            self.store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                                  (ident, "incoming", peer, 1795000000.0, body, "Unread", kind))
            self.store.db.execute("INSERT INTO message_notification_outbox VALUES(?)", (ident,))

    def hints(self):
        return self.events.read_text().count(RECEIVED) if self.events.exists() else 0

    def outbox(self):
        return self.store.db.execute("SELECT count(*) FROM message_notification_outbox").fetchone()[0]


class HandOff(Base):
    def test_an_mms_alone_is_handed_on_and_not_announced(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        arrived = []
        self.assertFalse(self.store.notify_pending(self.events, arrived_mms=arrived))
        self.assertEqual((arrived, self.hints(), self.outbox()), (["m" * 32], 0, 0))

    def test_a_text_beside_it_is_announced_once(self):
        self.arrive("s" * 32, "sms", "hello")
        self.arrive("m" * 32, "mms", "Multimedia message")
        arrived = []
        self.assertTrue(self.store.notify_pending(self.events, arrived_mms=arrived))
        self.assertEqual((arrived, self.hints(), self.outbox()), (["m" * 32], 1, 0))

    def test_without_the_list_every_message_is_announced_as_before(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        self.assertTrue(self.store.notify_pending(self.events))
        self.assertEqual((self.hints(), self.outbox()), (1, 0))

    def test_a_failed_hint_hands_nothing_on_and_keeps_the_outbox(self):
        self.arrive("s" * 32, "sms", "hello")
        self.arrive("m" * 32, "mms", "Multimedia message")
        arrived = []
        with self.assertRaises(OSError):
            self.store.notify_pending(Path(self.tmp.name) / "missing" / "events", arrived_mms=arrived)
        self.assertEqual((arrived, self.outbox()), ([], 2))


class Pending(Base):
    """A handed-on retrieval stays pending until flip-mms ends it; the next boot resumes it."""
    def pending(self):
        return self.store.db.execute("SELECT message, boot, attempts FROM mms_auto_pending ORDER BY message").fetchall()

    def hand_on(self, boot="boot-a"):
        self.arrive("m" * 32, "mms", "Multimedia message")
        with patch.dict(os.environ, FLIP_BOOT_ID=boot):
            self.store.notify_pending(self.events, arrived_mms=[])

    def resume(self, boot, automatic=True):
        with patch.dict(os.environ, FLIP_BOOT_ID=boot):
            return self.store.resume_pending(automatic)

    def test_a_handed_on_retrieval_is_pending_with_its_boot(self):
        self.hand_on()
        self.assertEqual([tuple(r) for r in self.pending()], [("m" * 32, "boot-a", 1)])

    def test_this_boots_own_are_never_resumed(self):
        self.hand_on()
        self.assertEqual(self.resume("boot-a"), ([], []))

    def test_the_next_boot_resumes_it_and_counts_the_attempt(self):
        self.hand_on()
        self.assertEqual(self.resume("boot-b"), (["m" * 32], []))
        self.assertEqual([tuple(r) for r in self.pending()], [("m" * 32, "boot-b", 2)])
        self.assertEqual(self.resume("boot-b"), ([], []))              # not twice in one boot

    def test_after_three_attempts_it_is_left_to_download_and_announced(self):
        self.hand_on()
        self.resume("boot-b"); self.resume("boot-c")                   # attempts 2, 3
        self.assertEqual(self.resume("boot-d"), ([], ["m" * 32]))
        self.assertEqual(self.pending(), [])

    def test_auto_retrieve_turned_off_since_leaves_it_to_download(self):
        self.hand_on()
        self.assertEqual(self.resume("boot-b", automatic=False), ([], ["m" * 32]))

    def test_one_retrieved_or_deleted_since_is_dropped(self):
        self.hand_on()
        with self.store.db:
            self.store.db.execute("DELETE FROM messages")
        self.assertEqual((self.resume("boot-b"), self.pending()), (([], []), []))


class Hook(Base):
    def setUp(self):
        super().setUp()
        self.settings = Path(self.tmp.name) / "settings"
        self.settings.mkdir()
        self.status = Path(self.tmp.name) / "modem.status"
        self.status.write_text("1234 1 1\n")                           # adapter pid, SIM ready, registered at home

    def run_hook(self, popen):
        env = {"FLIP_SMS_STORE": str(self.root), "FLIP_SMS_EVENTS": str(self.events),
               "FLIP_SETTINGS_DIR": str(self.settings), "FLIP_MODEM_STATUS": str(self.status)}
        with patch.dict(os.environ, env), patch("subprocess.Popen", side_effect=popen), \
                self.assertRaises(SystemExit):
            runpy.run_path(str(SMS_EVENT), run_name="__main__")

    def test_the_hook_starts_one_retrieval_per_new_mms_in_its_own_session(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        started = []
        self.run_hook(lambda argv, **kw: started.append((argv, kw.get("start_new_session"), kw.get("stdout"))))
        self.assertEqual(started, [(["/usr/local/sbin/flip-mms", "download", "m" * 32, "--announce"], True,
                                    subprocess.DEVNULL)])
        self.assertEqual((self.hints(), self.outbox()), (0, 0))       # flip-mms announces it, not the hook

    def test_a_retrieval_that_cannot_start_is_announced_by_the_hook(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        def refuse(argv, **kw):
            raise FileNotFoundError(2, "No such file or directory")
        self.run_hook(refuse)
        self.assertEqual(self.hints(), 1)

    def started(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        started = []
        self.run_hook(lambda argv, **kw: started.append(argv))
        return len(started), self.hints()

    def test_auto_retrieve_off_announces_it_at_once_and_retrieves_nothing(self):
        (self.settings / "mms_auto_retrieve").write_text("0\n")
        self.assertEqual(self.started(), (0, 1))

    def test_roaming_with_roaming_auto_retrieve_off_retrieves_nothing(self):
        self.status.write_text("1234 1 5\n")
        (self.settings / "mms_roaming_retrieve").write_text("0\n")
        self.assertEqual(self.started(), (0, 1))

    def test_roaming_with_both_on_retrieves_as_at_home(self):
        self.status.write_text("1234 1 5\n")
        self.assertEqual(self.started(), (1, 0))

    def test_roaming_auto_retrieve_off_matters_only_while_roaming(self):
        (self.settings / "mms_roaming_retrieve").write_text("0\n")
        self.assertEqual(self.started(), (1, 0))

    def test_a_pending_retrieval_of_an_earlier_boot_is_resumed_waiting_for_the_network(self):
        self.arrive("m" * 32, "mms", "Multimedia message")
        with patch.dict(os.environ, FLIP_BOOT_ID="boot-a"):
            self.store.notify_pending(self.events, arrived_mms=[])
        started = []
        with patch.dict(os.environ, FLIP_BOOT_ID="boot-b"):
            self.run_hook(lambda argv, **kw: started.append(argv))
        self.assertEqual(started, [["/usr/local/sbin/flip-mms", "download", "m" * 32, "--announce", "--wait-service"]])

    def test_a_text_starts_nothing(self):
        self.arrive("s" * 32, "sms", "hello")
        started = []
        self.run_hook(lambda argv, **kw: started.append(argv))
        self.assertEqual((started, self.hints()), ([], 1))


class Announce(Base):
    def flip_mms(self, *args):
        env = dict(os.environ, FLIP_SMS_STORE=str(self.root), FLIP_SMS_EVENTS=str(self.events), PYTHONPATH=os.pathsep.join(map(str, (LIB, ROOT / "tools/platform/atomic-file"))))   # the phone's /usr/local/lib/flip
        return subprocess.run([sys.executable, "-B", str(FLIP_MMS), *args], env=env, capture_output=True, text=True)

    def test_a_failed_retrieval_is_announced(self):
        done = self.flip_mms("download", "f" * 32, "--announce")         # no such message: it fails
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.hints(), 1)

    def test_its_end_takes_it_off_the_pending_list(self):
        self.arrive("f" * 32, "mms", "Multimedia message")
        with patch.dict(os.environ, FLIP_BOOT_ID="boot-a"):
            self.store.notify_pending(self.events, arrived_mms=[])
        self.flip_mms("download", "f" * 32, "--announce")             # it fails (no notification): still ended
        rows = self.store.db.execute("SELECT count(*) FROM mms_auto_pending").fetchone()[0]
        self.assertEqual(rows, 0)

    def test_without_announce_nothing_is_announced(self):
        self.flip_mms("download", "f" * 32)
        self.assertEqual(self.hints(), 0)


class Wording(Base):
    def cli(self, *args):
        env = dict(os.environ, FLIP_SMS_STORE=str(self.root), FLIP_SMS_EVENTS=str(self.events))
        return subprocess.run([sys.executable, "-B", str(FLIP_MESSAGE), *args], env=env, check=True,
                              capture_output=True, text=True).stdout

    def test_a_picture_without_text_is_a_picture_message_in_the_list_and_the_heads_up(self):
        self.arrive("m" * 32, "mms", "[MMS]")
        self.assertEqual(self.cli("threads-ui").split("\t")[5].strip(), "Picture message")
        self.assertEqual(self.cli("notifications-ui").split("\t")[5], "Picture message")

    def test_its_own_text_and_a_text_message_are_shown_as_they_are(self):
        self.arrive("m" * 32, "mms", "look at this")
        self.assertEqual(self.cli("notifications-ui").split("\t")[5], "look at this")
        self.assertEqual(self.cli("threads-ui").split("\t")[5].strip(), "look at this")


if __name__ == "__main__":
    unittest.main()
