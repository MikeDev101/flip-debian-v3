"""build/release-sources.py finds the pins of the sources it ships where the build scripts keep them."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_sources", ROOT / "build/release-sources.py")
release_sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_sources)


class Pins(unittest.TestCase):
    def test_the_kernel_tree_and_ffmpeg_are_found_as_the_build_pins_them(self):
        name, sha = release_sources.tcl_pin()
        self.assertEqual(name, "OT_T408DL_20250716.tar.xz")
        self.assertIn(f"SHA256={sha}", (ROOT / "build/build-bt-modules.sh").read_text())
        version, sha = release_sources.ffmpeg_pin()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertIn(sha, (ROOT / "tools/build-media.sh").read_text())


if __name__ == "__main__":
    unittest.main()
