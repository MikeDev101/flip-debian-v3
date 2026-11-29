"""The journey runner keeps the phone Silent: a journey that leaves the ringer mode changed
fails, and the mode is put back as it was (journey.ringer_changed). A fake phone stands in for the handset."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/acceptance/phone-journey"))
spec = importlib.util.spec_from_file_location("journey", ROOT / "tools/acceptance/phone-journey/journey.py")
journey = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journey)

SILENT, NORMAL = (0o600, b"0\n", 10100), (0o600, b"2\n", 10100)


class FakePhone:
    def __init__(self, now):
        self.now, self.writes = now, []

    def setting(self, name):
        assert name == "ringer_mode"
        return self.now

    def setting_put(self, name, held):
        self.writes.append((name, held))
        self.now = held


class RingerGuard(unittest.TestCase):
    def test_unchanged_passes_and_writes_nothing(self):
        phone = FakePhone(SILENT)
        self.assertIsNone(journey.ringer_changed(phone, SILENT))
        self.assertEqual(phone.writes, [])

    def test_left_in_normal_fails_and_is_put_back(self):
        phone = FakePhone(NORMAL)
        said = journey.ringer_changed(phone, SILENT)
        self.assertIn("ringer mode", said)
        self.assertEqual((phone.writes, phone.now), ([("ringer_mode", SILENT)], SILENT))

    def test_a_removed_file_is_put_back_too(self):
        phone = FakePhone(None)
        self.assertIsNotNone(journey.ringer_changed(phone, SILENT))
        self.assertEqual(phone.now, SILENT)


class Unreachable(unittest.TestCase):
    def test_an_unreachable_phone_is_a_note_not_a_crash(self):
        class Gone:
            def setting(self, name):
                raise journey.SettingOutcomeUnknown("Setting reply is unavailable", 255)
        said = journey.ringer_changed(Gone(), SILENT)
        self.assertIn("could not be read", said)


if __name__ == "__main__":
    unittest.main()
