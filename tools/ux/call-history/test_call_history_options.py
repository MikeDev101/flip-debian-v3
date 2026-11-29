#!/usr/bin/env python3
"""Call history Options act on the call they were opened on: the real ARM interface (build/gui/flip-ui, qemu-arm) on
the preview fixtures, driven by keys; the jobs it ran are what it did. Delete runs only after the confirmation,
Cancel runs nothing, Delete all on the full list deletes every finished call, Send message asks flip-message for
that number's conversation (its draft key)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"
HISTORY = "231,139"                      # Call key: dialer; left key: Call history (13-call-history)


def jobs(keys, kept=(("flip-call-log", ("delete", "delete-all")), ("flip-message", ("thread-for",))), seconds="4", mocks=None):
    with tempfile.TemporaryDirectory(prefix="call-history-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        rows = (work / "mock/flip-call-log.list-ui").read_text().splitlines()
        for name, text in (mocks or {}).items():
            (work / "mock" / name).write_text(text)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_JOB_LOG=str(work / "jobs"), FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"),
                   FLIPUI_EXIT_AFTER=seconds, FLIPUI_KEYSCRIPT=keys, FLIP_CONTACTS=str(work / "contacts"))
        (work / "settings").mkdir()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        ran = (work / "jobs").read_text().splitlines() if (work / "jobs").exists() else []
        keep = dict(kept)
        return [r.split("\t") for r in rows], [line for line in ran if line.split(" ")[0] in keep
                                                and line.split(" ")[1] in keep[line.split(" ")[0]]]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Options(unittest.TestCase):
    def test_delete_needs_the_confirmation_and_names_the_call(self):
        rows, ran = jobs(HISTORY + ",108,139,108,108,108,108,28,139")      # second call: Delete (after Select), then Delete
        self.assertEqual(ran, ["flip-call-log delete " + rows[1][0]])
        rows, ran = jobs(HISTORY + ",108,139,108,108,108,108,28,48")       # ... then Cancel
        self.assertEqual(ran, [])

    def test_delete_all_on_the_full_list(self):
        # The full list deletes every finished call. The Missed calls list (opened from the missed-call notice,
        # not reachable by keys on these fixtures) passes "missed"; that store path is tests/test_call_store.py.
        rows, ran = jobs(HISTORY + ",139,108,108,108,108,108,28,139")      # first call (a contact): Delete all
        self.assertEqual(ran, ["flip-call-log delete-all"])

    def test_send_message_asks_for_the_conversation_of_that_number(self):
        rows, ran = jobs(HISTORY + ",108,108,139,108,28")                  # third call (no contact): Send message
        self.assertEqual(ran, ["flip-message thread-for " + rows[2][4]])


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ContactOptions(unittest.TestCase):
    def test_send_message_to_the_focused_number(self):
        _, ran = jobs("138,28,139,28")                                     # Contacts, first contact, Options, Send message
        self.assertEqual(len(ran), 1)
        self.assertTrue(ran[0].startswith("flip-message thread-for +"), ran)


def notifications_texts():
    with tempfile.TemporaryDirectory(prefix="notifications-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="4",
                   FLIPUI_KEYSCRIPT="139:900", FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        return final.get("page", {}).get("title"), [i.get("text", "") for i in final["items"] if i.get("text")]


def share_first_contact():
    with tempfile.TemporaryDirectory(prefix="contact-share-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="5",
                   FLIPUI_KEYSCRIPT="138,28,139,108,28:900,48:600", FLIPUI_STATE_DUMP=str(work / "dump"),
                   FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        cards = {p.relative_to(work).as_posix(): p.read_text() for p in (work / "shared-contacts").rglob("*.vcf")} \
            if (work / "shared-contacts").is_dir() else {}
        return final.get("page", {}).get("title"), [i.get("text", "") for i in final["items"] if i.get("text")], cards


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ContactShare(unittest.TestCase):
    def test_share_attaches_that_contacts_card_to_a_new_message(self):
        title, texts, cards = share_first_contact()   # Contacts, first, Options, Share; Cancel keeps the fixture's saved draft aside
        self.assertEqual(title, "New message")
        self.assertIn("1 attachment", texts)
        self.assertEqual(len(cards), 1, cards)
        (name, card), = cards.items()
        self.assertRegex(name, r"^shared-contacts/[0-9]+/Alex Rivera\.vcf$")   # beside the store, not under Files
        self.assertIn("FN:Alex Rivera", card)
        self.assertTrue(card.startswith("BEGIN:VCARD"))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class AlertHistoryOptions(unittest.TestCase):
    # Settings, Notifications, Emergency alerts, Alert history (its row 8), the first alert, Options
    ALERTS = "28,7,28,108,108,28,28,108,108,108,108,108,108,108,108,28:900,139:600"     # Settings, Notifications, Emergency alerts
    KEPT = (("flip-alert", ("delete", "delete-all")),)

    def test_delete_and_delete_all_after_the_confirmation(self):
        _, ran = jobs(self.ALERTS + ",28:600,139:600", self.KEPT, "7")          # Delete, then Delete
        self.assertEqual(len(ran), 1); self.assertRegex(ran[0], r"^flip-alert delete [0-9a-f]{64}$")
        _, ran = jobs(self.ALERTS + ",28:600,48:600", self.KEPT, "7")           # ... then Cancel
        self.assertEqual(ran, [])
        _, ran = jobs(self.ALERTS + ",108,28:600,139:600", self.KEPT, "9")      # Delete all, then Delete
        self.assertEqual(ran, ["flip-alert delete-all"])


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MessagesListOptions(unittest.TestCase):
    def test_call_dials_the_conversations_number(self):
        _, ran = jobs("30:400,139:400,108,28:900", (("flip-call", ("dial",)),), "5",
                      {"flip-modemd": '{"candidate":false,"ecc":false}\n'})   # the dial policy's answer
        self.assertEqual(len(ran), 1, ran)
        self.assertRegex(ran[0], r"^flip-call dial '?\+[0-9]+'?$")

    def test_call_from_a_message_dials_its_number(self):
        # a conversation, the message's Options (stock menu_call), Call (second, after Reply)
        _, ran = jobs("30:400,28:1500,139:1200,108,28:900", (("flip-call", ("dial",)),), "6",
                      {"flip-modemd": '{"candidate":false,"ecc":false}\n'})
        self.assertEqual(len(ran), 1, ran)
        self.assertRegex(ran[0], r"^flip-call dial '?\+[0-9]+'?$")


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MissedCallRow(unittest.TestCase):
    def test_notifications_say_who_and_when(self):
        title, texts = notifications_texts()                              # Home, left key: Notifications
        self.assertEqual(title, "Notifications")
        self.assertIn("Missed call", texts)
        self.assertIn("10:18 AM", texts)                                  # the fixture's call, today
        self.assertFalse([t for t in texts if t.startswith("Missed calls (")], texts)


if __name__ == "__main__":
    unittest.main()
