"""The measured core must be one committed input set, even in a shared checkout."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("calendar_performance", HERE / "check.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="calendar-snapshot-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        self.original = probe.ROOT
        probe.ROOT = self.root
        self.addCleanup(setattr, probe, "ROOT", self.original)
        self.expected = {"tools/ux/calendar/" + name: (name + " committed\n").encode()
                         for name in probe.CORE_FILES}
        self.expected[probe.ATOMIC] = b"shared atomic committed\n"
        for name, data in self.expected.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "fixture")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.DEVNULL).decode().strip()

    def test_dirty_working_files_and_later_edits_cannot_change_frozen_inputs(self):
        commit = self.git("rev-parse", "HEAD")
        for name in self.expected:
            (self.root / name).write_bytes(b"#error another worker is editing\n")
        target = Path(self.temp.name) / "frozen"
        revision, hashes = probe.freeze_sources(target, "HEAD")
        self.assertEqual(revision, commit)
        for name, data in self.expected.items():
            self.assertEqual((target / name).read_bytes(), data)
            self.assertEqual(hashes[name], hashlib.sha256(data).hexdigest())
            (self.root / name).write_bytes(b"changed again\n")
            self.assertEqual((target / name).read_bytes(), data)
        fixture = (HERE / "measure.c").read_bytes()
        self.assertEqual((target / "measure.c").read_bytes(), fixture)
        self.assertEqual(hashes["measure.c"], hashlib.sha256(fixture).hexdigest())

    def test_unknown_revision_fails_instead_of_falling_back_to_working_files(self):
        with self.assertRaises(subprocess.CalledProcessError):
            probe.freeze_sources(Path(self.temp.name) / "invalid", "does-not-exist")


if __name__ == "__main__":
    unittest.main()
