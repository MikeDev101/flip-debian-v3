"""The interface's event loop (build/gui/platform.c) with the real ARM objects under qemu: gui_events_device.c. With a
headset connected and a song playing its table of 16 watches was full, and the camera said "Camera unavailable"
(2026-12-31)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GUI, CC = ROOT / "build/gui", "arm-linux-gnueabihf-gcc"


@unittest.skipUnless((GUI / "flip-ui").is_file() and shutil.which("qemu-arm") and shutil.which(CC),
                     "needs build/gui built, qemu-arm and the ARM compiler")
class Events(unittest.TestCase):
    def test_descriptors_and_children(self):
        subprocess.run(["make", "-s", "-C", str(GUI), "flip-ui"], check=True)        # objects of this source, not older ones
        objects = [str(path) for path in sorted((GUI / "obj").glob("*.o")) if path.name not in ("main.o", "native_drm.o")]
        with tempfile.TemporaryDirectory(prefix="gui-events-") as tmp:
            program = Path(tmp) / "events"
            subprocess.run([CC, "-static", "-O2", "-Wall", "-DLV_CONF_INCLUDE_SIMPLE", f"-I{GUI}", f"-I{GUI}/lvgl", "-o", str(program),
                            str(ROOT / "tests/gui_events_device.c"), *objects, str(GUI / "obj/liblvgl.a"), str(GUI / "obj/libvterm.a"),
                            "-lutil", "-lm"], check=True)
            env = dict(os.environ, FLIPUI_FAKEFB=f"{tmp}/fb0", FLIPUI_FAKEFB1=f"{tmp}/fb1", FLIPUI_MOCK=tmp)
            done = subprocess.run(["qemu-arm", str(program)], env=env, timeout=60, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("40 descriptors at once", done.stdout)


if __name__ == "__main__":
    unittest.main()
