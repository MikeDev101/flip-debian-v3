"""Visual voicemail between the message store, flip-sms and vvmd, on the host: vvmd and the modem are stand-ins here (vvmd
itself: tools/telephony/visual-voicemail/test.sh). Every number and password is made up."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SBIN = ROOT / "build/rootfs-overlay/usr/local/sbin"
sys.path[:0] = [str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"), str(ROOT / "tools/platform/sqlite-durability/inbound-dedup")]
import pdus                                              # noqa: E402
from message_store import MessageStore                   # noqa: E402

SIM = "ab" * 32
STATUS = ("//VVM:STATUS:st=R;rc=0;srv=vvm.example.com;ipt=143;u=2025550199@vvm.example.com;pw=4711;lang=en;g_len=180;vs_len=10;"
          "pw_len=4-9;smtp_u=2025550199@vvm.example.com;smtp_pw=4711;pm=Y")
SYNC = "//VVM:SYNC:ev=NM;id=77;c=1;t=v;s=2025550110;dt=29/12/2026 13:16 -0500;l=3"
# vvmd by busctl: on or off as a file says; every call noted. FAIL names a method that fails.
BUSCTL = """\
#!/usr/bin/python3
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
at = sys.argv.index("call")
path, interface, method = sys.argv[at + 2:at + 5]
arguments = sys.argv[at + 6:]
with open(here / "calls", "a") as calls:
    print(json.dumps([method, *([path.rsplit("/", 1)[1]] if interface.endswith(".Message") else []), *arguments]), file=calls)
if os.environ.get("FAIL") == method:
    sys.exit(1)
on = here / "on"
if method == "TurnOn":
    on.touch()
elif method == "TurnOff":
    on.unlink()
if method == "Open":
    print(json.dumps({"type": "b", "data": [on.exists()]}))
elif method == "Compose":
    print(json.dumps({"type": "s", "data": [{"activate": "Activate:dt=6", "deactivate": "Deactivate:dt=6"}[arguments[0]]]}))
"""


class VisualVoicemail(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        for name in ("run/flip", "etc/flip", "var/lib/flip/vvm", "store/messages"):
            (self.top / name).mkdir(parents=True)
        (self.top / "busctl").write_text(BUSCTL)
        (self.top / "sms").write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$(dirname "$0")/sent"\nexit ${SMS_EXIT:-0}\n')
        for name in ("busctl", "sms"):
            (self.top / name).chmod(0o755)
        self.sim(vvm_type_string="vvm_type_cvvm", vvm_destination_number_string="127")
        self.env = {**os.environ, "FLIP_VVM_ROOT": str(self.top), "FLIP_VVM_BUSCTL": str(self.top / "busctl"),
                    "FLIP_VVM_SMS": str(self.top / "sms"), "FLIP_SMS_STORE": str(self.top / "store"),
                    "PYTHONPATH": str(ROOT / "tools/telephony/visual-voicemail"), "FLIP_VVM_CARRIERS": str(ROOT / "tools/telephony/visual-voicemail/carriers.json")}
        self.count = 0

    def sim(self, operator="310260", name="T-Mobile - US", identity=SIM, **settings):
        (self.top / "run/flip/voicemail-config.json").write_text(json.dumps({"identity": identity}))
        (self.top / "etc/flip/carrier.json").write_text(json.dumps(
            {"sim_fingerprint": SIM, "operator": operator, "carrier": name}))
        (self.top / "run/flip/carrier-config.json").write_text(json.dumps(settings))

    def vvm(self, *arguments, **environment):
        return subprocess.run([str(SBIN / "flip-vvm"), *arguments], env={**self.env, **environment}, capture_output=True, text=True)

    def noted(self, name):
        path = self.top / name
        lines = path.read_text().splitlines() if path.exists() else []
        path.unlink(missing_ok=True)
        return [json.loads(line) for line in lines] if name == "calls" else lines

    def state(self, word):
        (self.top / "var/lib/flip/vvm/state").write_text(word + "\n")

    def receive(self, text, peer="127", **form):
        """The text as the phone gets it: PDUs in the spool, one ingest. The store's own answer: its waiting texts."""
        parts = [text[i:i + 60] for i in range(0, len(text), 60)]
        for number, part in enumerate(parts, 1):
            self.count += 1
            pdu = pdus.deliver(part, sender=peer, concat=(self.count - number & 255, len(parts), number) if parts[1:] else None,
                               **{**form, **({"binary": part.encode()} if "binary" in form else {})})
            (self.top / f"store/messages/{1000 + self.count}-1-n{self.count}.r{'0' * 16}.pdu").write_text(pdu + "\n")
        store = self.open_store()
        store.ingest()
        return store

    def open_store(self):
        os.environ.update(FLIP_SMS_STORE=str(self.top / "store"), FLIP_SMS_INBOX=str(self.top / "store/messages"))
        store = MessageStore()
        self.addCleanup(store.close)
        return store

    # --- which carriers, and turning on and off
    def test_which_carriers(self):
        self.assertEqual(self.vvm("open").stdout, "off\n")
        self.assertEqual(self.noted("calls"), [["Open", SIM, "cvvm", "//VVM", "310"]])
        for operator, name, expected in (("310260", "Mint Mobile", ["cvvm", "127"]), ("310410", "AT&T", ["ios", "94183567"]),
                                         ("311480", "Verizon", ["vvm3", "900080006200"])):
            with self.subTest(name):
                self.sim(operator, name)
                self.assertEqual(self.vvm("on").returncode, 0)
                self.assertEqual(self.noted("calls")[0][2], expected[0])
                self.assertEqual(self.noted("sent")[0].split()[1], expected[1])
        self.sim("23415", "Other", vvm_type_string="")
        self.assertEqual(self.vvm("open").stdout, "unsupported\n")
        self.sim("20801", "Orange", vvm_type_string="vvm_type_omtp", vvm_destination_number_string="999")
        self.assertEqual(self.vvm("open").stdout, "unsupported\n")
        self.sim(identity="cd" * 32)                    # the last SIM's settings are still there
        self.assertEqual(self.vvm("open").stdout, "nosim\n")
        refused = self.vvm("on")
        self.assertEqual((refused.returncode, refused.stderr), (1, "No SIM\n"))

    def test_on_and_off_tell_the_carrier(self):
        self.assertEqual(self.vvm("on").returncode, 0)
        self.assertEqual(self.noted("sent"), ["control 127 Activate:dt=6"])
        self.assertEqual(self.vvm("open").stdout, "on\n")
        self.assertEqual(self.noted("calls")[-1], ["Sync"])
        self.assertEqual(self.vvm("off").returncode, 0)
        self.assertEqual(self.noted("sent"), ["control 127 Deactivate:dt=6"])
        self.assertEqual(self.noted("calls")[-1], ["TurnOff"])

    def test_without_service_nothing_changes(self):
        failed = self.vvm("on", SMS_EXIT="1")
        self.assertEqual((failed.returncode, failed.stderr), (1, "Carrier not reached. Check mobile service\n"))
        self.assertFalse((self.top / "on").exists())
        self.vvm("on")
        self.state("ready")
        self.assertEqual(self.vvm("off", SMS_EXIT="1").returncode, 1)
        self.assertTrue((self.top / "on").exists())     # the carrier still sends its voicemail notices this way only
        self.assertEqual(self.vvm("again", SMS_EXIT="1").returncode, 1)
        self.assertTrue((self.top / "on").exists())
        self.state("unavailable")
        self.assertEqual(self.vvm("off", SMS_EXIT="1").returncode, 0)
        self.assertFalse((self.top / "on").exists())

    def test_a_text_that_may_have_gone_counts_as_sent(self):
        self.assertEqual(self.vvm("on", SMS_EXIT="3").returncode, 0)
        self.assertTrue((self.top / "on").exists())

    def test_heard_and_delete(self):
        self.assertEqual(self.vvm("heard", "a" * 36).stderr, "Visual voicemail is off\n")
        self.vvm("on")
        self.noted("calls")
        self.assertEqual(self.vvm("heard", "a" * 36).returncode, 0)
        self.assertEqual(self.vvm("delete", "b" * 36).returncode, 0)
        self.assertEqual([c for c in self.noted("calls") if c[0] != "Open"], [["MarkRead", "a" * 36], ["Delete", "b" * 36]])
        self.assertEqual(self.vvm("delete", "../x").returncode, 1)
        self.assertEqual(self.vvm("delete").returncode, 2)

    # --- the carrier's texts
    def test_the_carriers_texts_never_show(self):
        store = self.receive(STATUS)                    # two parts
        self.receive(SYNC)
        self.assertEqual([(peer, body) for _, peer, body in store.voicemail_texts()], [("127", STATUS), ("127", SYNC)])
        self.assertEqual(store.list(), [])
        self.assertEqual(store.db.execute("SELECT count(*) FROM message_notification_outbox").fetchone()[0], 0)
        self.assertEqual(store.db.execute("SELECT count(*) FROM parts").fetchone()[0], 0)
        self.assertEqual(store.db.execute("SELECT count(*) FROM raw_pdus WHERE hex IS NOT NULL").fetchone()[0], 0)
        self.assertEqual(list((self.top / "store/messages").iterdir()), [])
        self.receive("Look at //VVM:STATUS: in this", "+12025550110")
        self.assertEqual([row["body"] for row in store.list()], ["Look at //VVM:STATUS: in this"])

    def test_texts_to_an_application_port(self):
        """T-Mobile answers to port 1808 (seen 2026-12-29, 7-bit); others may send bytes, or more than one part."""
        blocked = "//VVM:STATUS:st=B;rc=0;srv=vvm.example.com"
        for text, form in ((blocked, {}), (blocked + ";a", {"binary": b""}), (STATUS, {}), (SYNC, {"binary": b""})):
            store = self.receive(text, port=1808, **form)
            self.assertEqual([body for _, _, body in store.voicemail_texts()][-1:], [text])
        self.assertEqual(len(store.voicemail_texts()), 4)
        for text in ("For another application", "For another application, in more than one part, which nobody here can use"):
            store = self.receive(text, port=5000)
        self.assertEqual(len(store.voicemail_texts()), 4)
        self.assertEqual(store.list(), [])
        self.assertEqual(store.db.execute("SELECT count(*) FROM message_notification_outbox").fetchone()[0], 0)
        self.assertEqual(store.db.execute("SELECT count(*) FROM raw_pdus WHERE hex IS NOT NULL").fetchone()[0], 3)

    def test_they_reach_vvmd_once(self):
        self.vvm("on")
        self.noted("calls")
        store = self.receive(STATUS)
        self.assertEqual(self.vvm("texts", FAIL="Text").returncode, 1)
        self.assertEqual(len(store.voicemail_texts()), 1)               # kept for the next time
        self.noted("calls")
        self.assertEqual(self.vvm("open").stdout, "on\n")
        self.assertIn(["Text", STATUS], self.noted("calls"))
        self.assertEqual(store.voicemail_texts(), [])

    def test_a_strangers_text_moves_no_mailbox(self):
        self.vvm("on")
        self.state("ready")
        store = self.receive(STATUS, "+12025550110")
        self.assertEqual(self.vvm("texts").returncode, 0)
        self.assertNotIn("Text", [c[0] for c in self.noted("calls")])
        self.assertEqual(store.voicemail_texts(), [])

    def test_texts_with_it_off_are_dropped(self):
        store = self.receive(SYNC)
        self.assertEqual(self.vvm("texts").returncode, 0)
        self.assertEqual(store.voicemail_texts(), [])

    # --- the text to the carrier
    def test_control_text(self):
        path, asked = str(self.top / "modem"), []
        server = socket.socket(socket.AF_UNIX)
        server.bind(path)
        server.listen()
        self.addCleanup(server.close)

        def modem():
            for reply in (b"OK\r\n", b"+CMGS: 7\r\nOK\r\n"):
                connection, _ = server.accept()
                with connection:
                    asked.append(connection.makefile().readline().strip())
                    connection.sendall(reply)
        thread = threading.Thread(target=modem)
        thread.start()
        done = subprocess.run([str(SBIN / "flip-sms"), "control", "127", "Activate:dt=6"], capture_output=True, text=True,
                              env={**self.env, "FLIP_MODEM_SOCK": path})
        thread.join(5)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(asked[0], "AT+CMGF=0")
        pdu = bytes.fromhex(asked[1].split('"')[1])
        self.assertEqual(pdu[1] & 0x20, 0)                              # no delivery report
        self.assertFalse((self.top / "store/messages.sqlite").exists())  # and no history


if __name__ == "__main__":
    unittest.main()
