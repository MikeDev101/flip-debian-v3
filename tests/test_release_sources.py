"""build/release-sources.py finds the pins of the sources it ships where the build scripts keep them."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_sources", ROOT / "build/release-sources.py")
release_sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_sources)


class Pins(unittest.TestCase):
    def test_ffmpeg_is_found_as_the_build_pins_it(self):
        version, sha = release_sources.ffmpeg_pin()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertIn(sha, (ROOT / "tools/build-media.sh").read_text())


if __name__ == "__main__":
    unittest.main()
