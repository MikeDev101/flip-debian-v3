"""The release name an image shows in Settings > About phone (tools/install/release.py): the tag only for exactly a tagged
version, and "Unreleased" with the commit for everything else."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/install"))
import release                                          # noqa: E402


class ReleaseName(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.commit("one")

    def git(self, *args):
        done = subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args], capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, text):
        (self.root / "file").write_text(text)
        self.git("add", "file")
        self.git("commit", "-q", "-m", text)

    def unreleased(self, mark=""):
        return "Unreleased (%s%s)" % (self.git("rev-parse", "--short=7", "HEAD"), mark)

    def test_a_tagged_version_is_its_tag(self):
        self.assertEqual(release.release(self.root), self.unreleased())            # no tag at all
        self.git("tag", "v1.2.0")
        self.assertEqual(release.release(self.root), "v1.2.0")
        self.git("tag", "-a", "-m", "x", "v1.3.0")                                   # annotated, on the same commit: preferred by Git
        self.assertEqual(release.release(self.root), "v1.3.0")

    def test_anything_else_is_not_a_release(self):
        self.git("tag", "v1.2.0")
        (self.root / "file").write_text("changed")
        self.assertEqual(release.release(self.root), self.unreleased("+"))
        self.commit("two")
        self.assertEqual(release.release(self.root), self.unreleased())
        self.git("tag", "baseline-3")                                              # a tag that names no version
        self.assertEqual(release.release(self.root), self.unreleased())

    def test_outside_a_checkout_it_stops(self):
        with tempfile.TemporaryDirectory() as empty, self.assertRaises(SystemExit):
            release.release(Path(empty))


if __name__ == "__main__":
    unittest.main()
