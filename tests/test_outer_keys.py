"""The side keys with the lid closed, on the real ARM interface (docs/ui/outer-display.md): they change neither the ringer
mode nor the volume, silence what rings, and the camera key shows the camera on the outer display. Music's part:
tools/ux/music/test_gui.py. Also what of a picture the outer panel is sent (native_drm_changed)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_menu_ui import BINARY, ROOT, keys, run

CLOSED, OPEN = "252=1:600", "252=0:600"
UP, DOWN, RINGER, CAMERA = "115", "114", "183", "212"
STORED = {"ringer_mode": "2\n", "volume": "60\n"}


def held(key, ms=700): return f"{key}=1:{ms},{key}=0:300"


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ClosedLid(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="outer-keys-"); self.addCleanup(self.tmp.cleanup)
        self.log, frame = Path(self.tmp.name) / "devices", Path(self.tmp.name) / "frame"
        frame.write_bytes(bytes((200, 120, 40, 255)) * (240 * 160) + bytes((40, 120, 200, 255)) * (240 * 160))
        self.extra = dict(FLIPUI_CAMERA_FRAME=str(frame), FLIPUI_DEVICE_LOG=str(self.log))

    def go(self, script, **extra):
        self.extra.update(extra); os.environ.update(self.extra)
        try: return run(script, settings=STORED)
        finally:
            for name in self.extra: del os.environ[name]

    def test_nothing_changes_while_closed(self):
        s = self.go(keys(CLOSED, UP, DOWN, DOWN, RINGER, RINGER, held(UP), held(DOWN), "0:300"))
        self.assertEqual({name: s["settings"][name] for name in STORED}, STORED)
        self.assertNotIn("vibrate", self.log.read_text() if self.log.exists() else "")

    def test_open_they_work_as_before(self):
        s = self.go(keys(CLOSED, RINGER, OPEN, RINGER, "0:300"))
        self.assertEqual(s["settings"]["ringer_mode"], "1\n")
        s = self.go(keys(CLOSED, OPEN, UP, "0:300"))
        self.assertNotEqual(s["settings"]["volume"], STORED["volume"])
        s = self.go(keys(CLOSED, f"{UP}=1:200", OPEN, f"{UP}=0:300"))         # pressed closed, let go open: nothing
        self.assertEqual(s["settings"]["volume"], STORED["volume"])

    def outer(self, script):
        """The outer display's last picture."""
        with tempfile.TemporaryDirectory(prefix="outer-keys-") as tmp:
            work = Path(tmp)
            subprocess.run([shutil.which("python3"), "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
            env = dict(os.environ, **self.extra, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                       FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_KEYSCRIPT=script, FLIPUI_EXIT_AFTER="17" if "11500" in script else "5", FLIP_LOCK_DIR=str(work / "lock"))
            subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            data = (work / "fb1").read_bytes()
            return [int.from_bytes(data[(y * 128 + 64) * 2:][:2], "little") for y in (10, 100)]     # its middle column

    def test_the_camera_opens_and_closes(self):
        five = lambda r, g, b: (r >> 3) << 11 | (g >> 2) << 5 | b >> 3
        view = [five(200, 120, 40), five(40, 120, 200)]                         # the frame's bottom above: the closed lid turns the lens over
        self.assertEqual(self.outer(keys(CLOSED, CAMERA)), view)
        self.assertNotEqual(self.outer(keys(CLOSED, CAMERA, CAMERA)), view)
        self.assertEqual(self.outer(keys(CLOSED, CAMERA, RINGER)), view)
        self.assertNotEqual(self.outer(keys(CLOSED, CAMERA, OPEN)), view)
        dark = "252=1:11500"
        self.assertNotEqual(self.outer(keys(dark, CAMERA)), view)              # the first press lights the display, no more
        self.assertEqual(self.outer(keys(dark, CAMERA, CAMERA)), view)
        s = self.go(keys(CLOSED, CAMERA, RINGER, UP, DOWN, "0:300"))            # its shutter is not the ringer
        self.assertEqual({name: s["settings"][name] for name in STORED}, STORED)


class Damage(unittest.TestCase):
    def test_what_changed(self):
        drm = next((d for d in ("/usr/include/libdrm", os.environ.get("LIBDRM_INCLUDE", "")) if d and (Path(d) / "drm_mode.h").exists()), None)
        if not drm: self.skipTest("needs libdrm's headers")
        with tempfile.TemporaryDirectory(prefix="damage-") as tmp:
            (Path(tmp) / "t.c").write_text('''
#include "native_drm.h"
#include <drm_mode.h>
#include <assert.h>
static unsigned short a[128 * 130], b[128 * 128];
static int is(int x1, int y1, int x2, int y2) { struct drm_mode_rect r; return native_drm_changed(a, 260, b, 256, 128, 128, &r) && r.x1 == x1 && r.y1 == y1 && r.x2 == x2 && r.y2 == y2; }
int main(void)
{
	struct drm_mode_rect r;
	a[128] = a[129] = 9;                                  /* past the line: not looked at */
	assert(!native_drm_changed(a, 260, b, 256, 128, 128, &r));
	b[0] = 1; assert(is(0, 0, 1, 1));
	b[127 * 128 + 127] = 1; assert(is(0, 0, 128, 128));
	b[0] = 0; assert(is(127, 127, 128, 128));
	b[100 * 128 + 20] = b[101 * 128 + 60] = 5; b[127 * 128 + 127] = 0; assert(is(20, 100, 61, 102));
	return 0;
}
''')
            subprocess.run([os.environ.get("HOST_CC", "gcc"), "-fsanitize=address,undefined", "-ffunction-sections", "-Wl,--gc-sections", "-I" + drm, "-I" + str(ROOT / "build/gui"),
                            "-o", tmp + "/t", tmp + "/t.c", str(ROOT / "build/gui/native_drm.c"), "-ldrm"], check=True)
            subprocess.run([tmp + "/t"], check=True)


if __name__ == "__main__":
    unittest.main()
