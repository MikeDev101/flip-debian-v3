"""flip-carrier publishes the SIM's own number (AT+CNUM) for the message store: written for the SIM, mode
0640; removed when the SIM gives none; left as it was when the query fails. And the store then leaves this phone out
of a group picture's conversation."""
import importlib.machinery
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
carrier = importlib.machinery.SourceFileLoader(
    "flipcarrier_line1", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-carrier")).load_module()

ANSWER = '+CNUM: "004C0069006E0065","+12125550099",145,0,4\r\nOK\r\n'


class Line1(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "line1"

    def publish(self, answer=None, error=None):
        old = os.umask(0o077)                                     # as flip-carrier runs on the phone (found there)
        try:
            with patch.object(carrier, "at", side_effect=error, return_value=answer):
                carrier.publish_line1(self.path)
        finally:
            os.umask(old)

    def test_the_sims_number_is_written_for_the_store(self):
        self.publish(ANSWER)
        self.assertEqual(self.path.read_text(), "+12125550099\n")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)

    def test_a_sim_without_a_number_leaves_none_behind(self):
        self.path.write_text("+12125550098\n")                    # the previous SIM's
        self.publish("OK\r\n")
        self.assertFalse(self.path.exists())

    def test_a_failed_query_changes_nothing(self):
        self.path.write_text("+12125550099\n")
        self.publish(error=OSError(111, "Connection refused"))
        self.publish("ERROR\r\n")
        self.assertEqual(self.path.read_text(), "+12125550099\n")


class GroupWithoutThisPhone(unittest.TestCase):
    def test_a_group_picture_leaves_this_phone_out_once_its_number_is_known(self):
        sys.path.insert(0, str(ROOT / "tools/telephony/mms"))
        sys.path.insert(0, str(ROOT / "tools/platform/atomic-file"))
        import conversations as C
        from message_store import MessageStore
        from mms_store import MmsStore
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, FLIP_REGION="US"):
            os.environ.pop("FLIP_LINE1", None)
            store, mms = MessageStore(tmp), MmsStore(tmp)
            try:
                with store.db:
                    store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                                     ("a" * 32, "incoming", "+12125550101", 10, "[MMS]", "Unread", "mms"))
                with mms.db:
                    mms.db.execute("INSERT INTO mms(message,sender,recipients,updated) VALUES(?,?,?,?)",
                                   ("a" * 32, "+12125550101", json.dumps(["+12125550099", "+12125550100"]), 100))
                (Path(tmp) / "line1").write_text("+12125550099\n")            # what flip-carrier publishes
                with patch.object(C, "Path", wraps=Path) as paths:            # no /etc/flip/line1 on the host
                    paths.side_effect = lambda p: Path(tmp) / "absent" if str(p) == "/etc/flip/line1" else Path(p)
                    participants = set(json.loads(C.threads(store)[0]["participants"]))
                self.assertEqual(participants, {"+12125550100", "+12125550101"})
            finally:
                store.close(); mms.db.close()


if __name__ == "__main__":
    unittest.main()
