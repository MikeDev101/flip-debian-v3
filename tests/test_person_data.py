"""The person's data handed to the GUI's user (docs/platform/privileges.md, The GUI): person.own in the stores'
root writers, and flip-person-data at boot. Host tests run without root: chown is recorded (person.own patched; the
boot script finds stand-ins for chown, chmod and id first on PATH)."""
import shutil, os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
SCRIPT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-person-data"
sys.path.insert(0, str(LIB))
import person  # noqa: E402


class Own(unittest.TestCase):
    def test_root_gives_to_flip_ui_without_following_links(self):
        entry = mock.Mock(pw_uid=10100, pw_gid=10100)
        with mock.patch("os.geteuid", return_value=0), mock.patch("pwd.getpwnam", return_value=entry) as name, \
                mock.patch("os.chown") as chown, mock.patch("os.fchown") as fchown:
            person.own("/x/calls.sqlite"); person.own(7)
        name.assert_called_with("flip-ui")
        chown.assert_called_once_with("/x/calls.sqlite", 10100, 10100, follow_symlinks=False)
        fchown.assert_called_once_with(7, 10100, 10100)

    def test_nothing_when_not_root_or_without_the_user(self):
        with mock.patch("os.geteuid", return_value=10100), mock.patch("os.chown") as chown:
            person.own("/x")
        chown.assert_not_called()
        with mock.patch("os.geteuid", return_value=0), mock.patch("pwd.getpwnam", side_effect=KeyError), \
                mock.patch("os.chown") as chown:
            person.own("/x")
        chown.assert_not_called()

    def test_the_stores_give_their_databases(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("person.own") as own:
            import call_store, message_store
            call_store.CallStore(d, boot="b").close()
            message_store.MessageStore(d)
        owned = [Path(str(c.args[0])).name for c in own.call_args_list if isinstance(c.args[0], (str, Path))]
        self.assertIn("calls.sqlite", owned); self.assertIn("messages.sqlite", owned)


STUB = """#!/bin/sh
echo "$(basename "$0") $*" >> "$LOG"
case "$(basename "$0")" in id) [ -n "$NO_USER" ] && exit 1; echo 10100 ;; esac
exit 0
"""


class OneId(unittest.TestCase):
    def test_the_c_writers_id_is_our_ids(self):
        table = dict(line.split("\t")[:2] for line in (ROOT / "build/rootfs-overlay/usr/share/flip/our-ids").read_text().splitlines()
                     if line and not line.startswith("#"))
        header = (ROOT / "build/tools/flip-person.h").read_text()
        self.assertIn(f"#define FLIP_PERSON_UID {table['flip-ui']}\n", header)
        self.assertIn(f"#define FLIP_PERSON_GID {table['flip-ui']}\n", header)
        self.assertIn(f"#define FLIP_PARSE_UID {table['flip-parse']}\n", header)


class BootHandOver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"; self.lib = self.root / "var/lib/flip"
        (self.lib / "media/DCIM").mkdir(parents=True); (self.lib / "media/DCIM/a.jpg").write_text("x")
        (self.lib / "calls.sqlite").write_text(""); (self.lib / "radio").mkdir(); (self.lib / "radio/voicemail").write_text("0")
        (self.lib / "deploy").mkdir()
        os.symlink("radio/voicemail", self.lib / "voicemail")
        os.symlink("/etc/shadow", self.lib / "wallpaper")              # a link is never followed or handed over
        self.bin = Path(self.tmp.name) / "bin"; self.bin.mkdir()
        for name in ("chown", "chmod", "id"):
            (self.bin / name).write_text(STUB); (self.bin / name).chmod(0o755)
        self.log = Path(self.tmp.name) / "log"

    def run_script(self, **extra):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", FLIP_PERSON_ROOT=str(self.root), LOG=str(self.log), **extra)
        done = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        return done.returncode, self.log.read_text().splitlines() if self.log.exists() else []

    def test_hands_the_stores_over_and_nothing_else(self):
        code, calls = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn(f"chown root:flip-ui {self.lib}", calls); self.assertIn(f"chmod 3771 {self.lib}", calls)
        handed = " ".join(c for c in calls if c.startswith("chown -h"))
        for path in ("calls.sqlite", "media", "media/DCIM", "media/DCIM/a.jpg"):
            self.assertIn(str(self.lib / path) + " ", handed + " ")
        for path in ("radio", "deploy", "voicemail", "wallpaper", "/etc/shadow"):
            self.assertNotIn(str(self.lib / path) if not path.startswith("/") else path, handed)

    def test_the_persons_settings_and_not_the_systems(self):
        etc = self.root / "etc/flip"; etc.mkdir(parents=True)
        for name in ("volume", "mobile_data", "carrier.json", "autostart-modem"):
            (etc / name).write_text("1\n")
        os.symlink("/etc/shadow", etc / "ringer_mode")                 # a link is never handed over
        code, calls = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn(f"chown root:flip-ui {etc}", calls); self.assertIn(f"chmod 3775 {etc}", calls)
        self.assertIn(f"chown -h 10100 {etc}/volume", calls); self.assertIn(f"chown -h 10100 {etc}/mobile_data", calls)
        for name in ("carrier.json", "autostart-modem", "ringer_mode"):
            self.assertFalse([c for c in calls if c.endswith(f"/{name}")], name)

    def test_a_fresh_image_without_the_store_folder(self):
        # first boot of a new install: /var/lib/flip does not exist yet; it is made, and /etc/flip is still handed over
        shutil.rmtree(self.lib)
        etc = self.root / "etc/flip"; etc.mkdir(parents=True); (etc / "volume").write_text("1\n")
        code, calls = self.run_script()
        self.assertEqual(code, 0)
        self.assertTrue(self.lib.is_dir())
        self.assertIn(f"chown root:flip-ui {self.lib}", calls); self.assertIn(f"chmod 3771 {self.lib}", calls)
        self.assertIn(f"chown root:flip-ui {etc}", calls); self.assertIn(f"chmod 3775 {etc}", calls)
        self.assertIn(f"chown -h 10100 {etc}/volume", calls)

    def test_a_link_in_place_of_the_store_folder(self):
        shutil.rmtree(self.lib); os.symlink("/etc", self.lib)
        etc = self.root / "etc/flip"; etc.mkdir(parents=True)
        code, calls = self.run_script()
        self.assertEqual(code, 1)
        self.assertFalse([c for c in calls if str(self.lib) in c])
        self.assertIn(f"chmod 3775 {etc}", calls)

    def test_no_user_changes_nothing(self):
        self.assertEqual(self.run_script(NO_USER="1"), (0, ["id -u flip-ui"]))


if __name__ == "__main__":
    unittest.main()
