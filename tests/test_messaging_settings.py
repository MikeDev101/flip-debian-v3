"""Messages > Options > Settings (stock Messaging settings, gflip_preferences.xml): Auto-retrieve and Roaming
auto-retrieve, switches on by default, stored as mms_auto_retrieve and mms_roaming_retrieve (flip-sms-event reads
them). Reached from a conversation's Options, and on an empty list from the left key's Options (New, Settings), New
staying on the centre key. The GUI under qemu with the preview fixtures."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_copy_paste as h                     # noqa: E402  the GUI under qemu, its dumps

MESSAGES, LEFT, OK, DOWN, MARK = "30:1500", "139:900", "28:1200", "108:400", "0:300"


def labels(dump):
    """The rows' words, without their icons (symbol-font glyphs, private-use characters)."""
    return [r for r in h.rows(dump) if not all(0xE000 <= ord(c) <= 0xF8FF for c in r)]


def switches(dump):
    return [i.get("on") for i in dump["items"] if i.get("kind") == "switch"]


@unittest.skipUnless(h.BINARY.is_file(), "needs build/gui/flip-ui and qemu-arm")
class MessagingSettings(unittest.TestCase):
    def test_a_conversations_options_end_with_settings_and_open_the_two_switches(self):
        # the first conversation's Options; Down to its last row, Settings
        menu, = h.run(f"{MESSAGES},{LEFT},{MARK}")
        self.assertEqual(h.title(menu), "Options")
        self.assertEqual(h.rows(menu)[-1:], ["Settings"])
        downs = ",".join([DOWN] * (len(h.rows(menu)) - 1))
        page, toggled = h.run(f"{MESSAGES},{LEFT},{downs},{OK},{MARK},{OK},{MARK}", seconds="14")
        self.assertEqual((h.title(page), labels(page)), ("Settings", ["Auto-retrieve", "Roaming auto-retrieve"]))
        self.assertEqual(switches(page), [True, True])              # stock: both on
        self.assertEqual(switches(toggled), [False, True])          # OK on Auto-retrieve: off

    def test_an_empty_list_offers_new_and_settings_on_its_left_key(self):
        empty, menu = h.run(f"{MESSAGES},{MARK},{LEFT},{MARK}", mocks={"flip-message.threads-ui": ""})
        self.assertEqual((h.role(empty, "soft-left"), h.role(empty, "soft-middle")), ("Options", "New"))
        self.assertEqual((h.title(menu), h.rows(menu)), ("Options", ["New", "Settings"]))



@unittest.skipUnless(h.BINARY.is_file(), "needs build/gui/flip-ui and qemu-arm")
class NotRetrieved(unittest.TestCase):
    def options(self, downloadable):
        mid = "1" * 32
        show = (f"{mid}\tincoming\tUnread\tNov 16, 10:24 AM\t+15550100100\tMultimedia message\n"
                f"{mid}\tmeta\tmms\t0\t{downloadable}\t\n")
        menu, = h.run(f"{h.MESSAGE_OPTIONS},{MARK}", mocks={"flip-message.show-ui": show})
        every = [i["text"] for i in menu["items"] if i.get("kind") == "text" and i.get("role") is None and i.get("text")]
        return h.title(menu), [r for r in every if not all(0xE000 <= ord(c) <= 0xF8FF for c in r)]   # below the fold too

    def test_a_message_not_retrieved_offers_download_and_nothing_of_its_placeholder_text(self):
        title, rows = self.options(1)
        self.assertEqual(title, "Options")
        self.assertIn("Download", rows)
        self.assertNotIn("Forward", rows)
        self.assertNotIn("Copy text", rows)

    def test_a_retrieved_one_keeps_forward_and_copy_text(self):
        title, rows = self.options(0)
        self.assertIn("Forward", rows)
        self.assertIn("Copy text", rows)
        self.assertNotIn("Download", rows)


@unittest.skipUnless(h.BINARY.is_file(), "needs build/gui/flip-ui and qemu-arm")
class FailedSend(unittest.TestCase):
    """A send that failed after the store took the message closes the composer, as stock's (the conversation
    shows it Failed, with Resend); one refused before the store keeps the composer and its content."""
    def after_send(self, answer):
        draft = "new\t+15550100100\tHello there\t\t\t\n"
        dumps = h.run(f"{h.NEW_MESSAGE},{MARK},{OK},{MARK}", draft=draft, seconds="12",
                      mocks={"flip-message.send": answer})
        return dumps

    def test_a_failure_kept_as_failed_closes_the_composer(self):
        before, after = self.after_send("#exit 1\nFAILED\nSTORED\n")
        self.assertEqual(h.title(before), "New message")
        self.assertNotEqual(h.title(after), "New message")
        self.assertEqual(h.toast(after), "Not sent")

    def test_a_refusal_before_the_store_keeps_the_composer(self):
        before, after = self.after_send("#exit 1\nFAILED\n")
        self.assertEqual((h.title(after), h.toast(after)), ("New message", "Not sent"))
        self.assertIn("Hello there", h.fields(after))

if __name__ == "__main__":
    unittest.main()
