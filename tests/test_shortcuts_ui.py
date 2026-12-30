"""Shortcuts (Home, right key): added and removed with the keypad; what Minimal mode hides stays in the file."""
import shutil
import unittest

from test_route_to_voicemail import BINARY, interface


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Shortcuts(unittest.TestCase):
    def test_remove(self):
        kept = {"shortcuts": "Phone\nContacts\nTerminal\n", "minimal_mode": "1\n"}
        title, texts, _ = interface("48:900,139:600", settings=kept)
        self.assertIn("Remove", texts)
        title, texts, after = interface("48:900,108:300,139:600,108:300,28:900", seconds="6", settings=kept)
        self.assertEqual((title, after["shortcuts"]), ("Shortcuts", "Phone\nTerminal\n"))
        self.assertIn("Phone", texts); self.assertNotIn("Contacts", texts)

    def test_the_last_one_removed_then_one_added(self):
        title, texts, after = interface("48:900,139:600,108:300,28:900", seconds="6", settings={"shortcuts": "Phone\n"})
        self.assertEqual(after["shortcuts"], ""); self.assertIn("No shortcuts", texts)
        _, _, after = interface("48:900,28:600,28:900", seconds="6", settings={"shortcuts": ""})
        self.assertEqual(after["shortcuts"], "Phone\n")
        _, _, after = interface("48:900,139:600,28:600,28:900", seconds="6", settings={"shortcuts": "Phone\n"})
        self.assertEqual(after["shortcuts"], "Phone\nMessages\n")


if __name__ == "__main__":
    unittest.main()
