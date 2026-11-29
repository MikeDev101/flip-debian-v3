"""tools/flip-reflash.py, the parts that run on the host: which data paths are accepted, what the report lists, and
the stream of carried entries (owners, modes and times kept; a hard link to a file that is not carried made a copy;
nothing outside the data paths). The phone steps are run on the phone."""
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("flip_reflash", ROOT / "tools/flip-reflash.py")
reflash = importlib.util.module_from_spec(spec); spec.loader.exec_module(reflash)


def entry(archive, name, content=None, kind=tarfile.REGTYPE, link="", mode=0o600, uid=1001, gid=1001):
    info = tarfile.TarInfo(name); info.type, info.linkname, info.mode, info.uid, info.gid = kind, link, mode, uid, gid
    info.mtime = 1700000000
    if content is not None:
        info.size = len(content)
    archive.addfile(info, io.BytesIO(content) if content is not None else None)


class Reflash(unittest.TestCase):
    def test_data_paths_must_be_plain(self):
        self.assertEqual(reflash.checked_data(["/var/lib/flip", "/etc/flip"]), ["var/lib/flip", "etc/flip"])
        for bad in ("/", "var/lib/flip", "/var/../etc", "/var//lib", "/var/lib/flip/", "/./etc"):
            with self.subTest(bad=bad), self.assertRaises(reflash.Stop):
                reflash.checked_data([bad])

    def test_the_manifest_data_paths_are_plain(self):
        self.assertIn("var/lib/flip", reflash.checked_data(reflash.install.data_paths()))

    def test_report_lists_only_what_would_be_lost(self):
        names = ["./var/lib/flip/messages.sqlite", "./usr/bin/x", "./etc/by-hand.conf", "./var/cache/apt/x",
                 "./var/lib/dpkg/status", "./etc/dir/"]
        members = []
        for name in names:
            info = tarfile.TarInfo(name.rstrip("/")); info.type = tarfile.DIRTYPE if name.endswith("/") else tarfile.REGTYPE
            members.append(info)
        lost = reflash.report(members, ["var/lib/flip"], {"usr/bin/x"})
        self.assertEqual(lost, ["etc/by-hand.conf"])                   # carried, in the image, caches: not lost

    def test_carried_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "root.tar"
            with tarfile.open(path, "w", format=tarfile.GNU_FORMAT) as archive:
                entry(archive, "./etc/wpa_supplicant/wpa_supplicant-wlan0.conf.candidate", b"network={}\n")
                entry(archive, "./etc/wpa_supplicant/wpa_supplicant-wlan0.conf", kind=tarfile.LNKTYPE,
                      link="./etc/wpa_supplicant/wpa_supplicant-wlan0.conf.candidate")
                entry(archive, "./var/lib/flip", kind=tarfile.DIRTYPE, mode=0o711, uid=0, gid=0)
                entry(archive, "./var/lib/flip/messages.sqlite", b"sqlite", mode=0o600, uid=0, gid=0)
                entry(archive, "./var/lib/flip/radio", kind=tarfile.DIRTYPE, mode=0o700)
                entry(archive, "./var/lib/flip/radio/voicemail", b"3\n", mode=0o640)
                entry(archive, "./var/lib/flip-other/x", b"no")                  # a prefix, not the path
                entry(archive, "./usr/bin/x", b"no")
            out = io.BytesIO()
            count = reflash.write_carried(path, ["var/lib/flip", "etc/wpa_supplicant/wpa_supplicant-wlan0.conf"], out)
            self.assertEqual(count, 5)
            out.seek(0)
            with tarfile.open(fileobj=out) as carried:
                got = {m.name: m for m in carried.getmembers()}
                self.assertEqual(sorted(got), ["./etc/wpa_supplicant/wpa_supplicant-wlan0.conf", "./var/lib/flip",
                                               "./var/lib/flip/messages.sqlite", "./var/lib/flip/radio",
                                               "./var/lib/flip/radio/voicemail"])
                store = got["./etc/wpa_supplicant/wpa_supplicant-wlan0.conf"]
                self.assertTrue(store.isfile())                             # a copy, not a link to what is not carried
                self.assertEqual(carried.extractfile(store).read(), b"network={}\n")
                voicemail = got["./var/lib/flip/radio/voicemail"]
                self.assertEqual((voicemail.mode, voicemail.uid, voicemail.gid, voicemail.mtime), (0o640, 1001, 1001, 1700000000))
                self.assertEqual(got["./var/lib/flip"].mode, 0o711)


if __name__ == "__main__":
    unittest.main()
