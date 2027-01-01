"""tools/open-source/phone-notice.py: the phone's /usr/share/doc/flipian/copyright (Settings > About phone > Legal info,
first entry) is NOTICE, the project's LICENSE and every licence file NOTICE names, each once; a named licence file that
is missing stops it, and a file Git does not track is never taken (the stock firmware's directory is in the tree)."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("phone_notice", HERE / "phone-notice.py")
notice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notice)


def repository(files):
    """A Git repository in a temporary directory holding FILES ({path: text}), all of them tracked."""
    tmp = tempfile.TemporaryDirectory(prefix="phone-notice-")
    root = Path(tmp.name)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    return tmp, root


class PhoneNotice(unittest.TestCase):
    def test_the_real_text(self):
        out = subprocess.run([sys.executable, "-I", "-B", str(HERE / "phone-notice.py")], capture_output=True, text=True, check=True).stdout
        text = (ROOT / "NOTICE").read_text()
        self.assertTrue(out.startswith(text.rstrip("\n") + "\n"))
        self.assertIn("\n\nLICENSE\n-------\n" + (ROOT / "LICENSE").read_text(), out)
        for name in ("build/gui/vterm/LICENSE", "build/gui/fonts/Roboto-LICENSE.txt", "build/tools/boot-art-LICENSE.txt",
                     "build/rootfs-overlay/usr/share/flip/t9-NOTICE.txt", "build/rootfs-overlay/usr/share/flip/carrier-data-NOTICE.txt",
                     "build/rootfs-overlay/usr/share/flip/phone-number-NOTICE.txt", "build/rootfs-overlay/usr/share/flip/stock-media-NOTICE.md",
                     "build/rootfs-overlay/usr/share/doc/flip-media/FFmpeg-LICENSE", "build/rootfs-overlay/usr/share/doc/flip-media/zlib-copyright",
                     *sorted(str(p.relative_to(ROOT)) for p in (HERE / "licences").iterdir())):
            heading = "\n\n%s\n%s\n" % (name, "-" * len(name))
            self.assertEqual(out.count(heading), 1, name)          # each once (vterm's is named twice in NOTICE)
            self.assertIn(heading + (ROOT / name).read_text().rstrip("\n") + "\n", out)
        self.assertEqual(out, subprocess.run([sys.executable, "-I", "-B", str(HERE / "phone-notice.py")], capture_output=True,
                                             text=True, check=True).stdout)              # the same bytes every time

    def test_named_directory_gives_its_licence_files_and_only_tracked_ones(self):
        tmp, root = repository({"NOTICE": "Things in lib/thing/, and docs: doc/README-LICENSE.\n", "LICENSE": "MIT\n",
                                "lib/thing/code.c": "int x;\n", "lib/thing/COPYING-NOTICE": "thing's notice\n",
                                "doc/README-LICENSE": "readme licence\n"})
        with tmp:
            (root / "lib/thing/LICENSE").write_text("untracked\n")       # beside them, never added
            out = notice.build(root, root)
            self.assertEqual(out, "Things in lib/thing/, and docs: doc/README-LICENSE.\n"
                                  "\n\nLICENSE\n-------\nMIT\n"
                                  "\n\nlib/thing/COPYING-NOTICE\n------------------------\nthing's notice\n"
                                  "\n\ndoc/README-LICENSE\n------------------\nreadme licence\n")

    def test_a_named_licence_file_that_is_missing_stops_it(self):
        tmp, root = repository({"NOTICE": "Its licence: lib/LICENSE.txt.\n", "LICENSE": "MIT\n"})
        with tmp, self.assertRaises(SystemExit) as stopped:
            notice.build(root, root)
        self.assertIn("lib/LICENSE.txt", str(stopped.exception))

    def test_the_manifest_installs_it_and_lvgl_licence(self):
        lines = (ROOT / "tools/install/manifest.txt").read_text().splitlines()
        self.assertIn("gen 0644 /usr/share/doc/flipian/copyright tools/open-source/phone-notice.py", lines)
        self.assertIn("file 0644 build/gui/lvgl/LICENCE.txt /usr/share/doc/lvgl/copyright", lines)


if __name__ == "__main__":
    unittest.main()
