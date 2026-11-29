#!/usr/bin/env python3
"""stock-identities.py and android-as: Android init's identity rules (no group = gid 0, first group primary,
capabilities, root keeps root's), the normal-boot file set (every /etc/init/*.rc, hw/init.mt6739.rc and its imports,
never the META/factory files), a conflicting duplicate stops the run, the committed table is what the stock image
gives (when the image is present), and android-as turns a row into exactly that setpriv call or refuses."""
import importlib.util
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
spec = importlib.util.spec_from_file_location("stock_identities", HERE / "stock-identities.py")
ids = importlib.util.module_from_spec(spec); spec.loader.exec_module(ids)
TABLE = ROOT / "build/rootfs-overlay/usr/share/flip/stock-identities"
ANDROID_AS = ROOT / "build/rootfs-overlay/usr/local/bin/android-as"
OURS = ROOT / "build/rootfs-overlay/usr/share/flip/our-identities"
IDS = ROOT / "build/rootfs-overlay/usr/share/flip/android-ids"
ANDROID_IDS = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-android-ids"
OUR_IDS = ROOT / "build/rootfs-overlay/usr/share/flip/our-ids"
EXTRA = ROOT / "build/rootfs-overlay/usr/share/flip/extra-groups"
INITRAMFS = ROOT / "build/initramfs/init"
RIL_GROUPS = "3005,3004,2001,3003,9998,1005,1007,3009,3010,1028,1015,1000"          # stock's vendor.ril-daemon-mtk
OWNERS = ROOT / "build/rootfs-overlay/usr/share/flip/stock-owners"
APPLIER = ROOT / "build/tools/flip-stock-owners.c"
spec2 = importlib.util.spec_from_file_location("stock_owners", HERE / "stock-owners.py")
owners = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(owners)
IMAGE = ROOT / "stock/vendor/vendor.img"
# a debugfs that serves a fixture directory: "ls -p DIR" and "cat PATH"
DEBUGFS = r'''#!/bin/sh
cmd=$2; img=$3; set -- $cmd
case "$1" in
ls) for f in "$img$3"/*; do [ -f "$f" ] && echo "/1/100644/0/0/${f##*/}/$(wc -c < "$f")/"; done ;;
cat) cat "$img$2" 2>/dev/null ;;
esac
'''


class Rules(unittest.TestCase):
    def test_android_init_defaults(self):
        self.assertEqual(ids.row("a", "system", [], None, "/x.rc", "/vendor/bin/a").split("\t")[1:5], ["1000", "0", "-", "-"])
        self.assertEqual(ids.row("b", "root", [], None, "/x.rc", "/b").split("\t")[1:5], ["0", "0", "-", "all"])
        self.assertEqual(ids.row("c", "radio", ["radio", "inet", "log"], ["NET_ADMIN", "WAKE_ALARM"], "/x.rc", "/c").split("\t")[1:5],
                         ["1001", "1001", "3003,1007", "net_admin,wake_alarm"])
        self.assertEqual(ids.row("d", "root", ["root"], [], "/x.rc", "/d").split("\t")[4], "-")    # an empty line: none
        with self.assertRaises(ids.Stock):
            ids.row("e", "nosuchuser", [], None, "/x.rc", "/e")


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="stock-ids-"); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.image = base / "img"
        (self.image / "etc/init/hw").mkdir(parents=True)
        (base / "bin").mkdir(); (base / "bin/debugfs").write_text(DEBUGFS); (base / "bin/debugfs").chmod(0o755)
        self.path = f"{base / 'bin'}:{os.environ['PATH']}"
        self.put("etc/init/fuel.rc", "service fuelgauged /vendor/bin/fuelgauged\n    class core\n    user system  # comment\n    group system\n")
        self.put("etc/init/hw/init.mt6739.rc", "import ${ro.vendor.rc}init.modem.rc\nimport /vendor/etc/init/hw/absent.rc\n"
                 "service thermal /vendor/bin/thermal\n    user system\n    group system\n")
        self.put("etc/init/hw/init.modem.rc", "service ccci_fsd /vendor/bin/ccci_fsd 0\n    user radio\n    group radio system\n")
        self.put("etc/init/hw/meta_init.rc", "service fuelgauged /vendor/bin/fuelgauged\n    user root\n")

    def put(self, relative, text):
        (self.image / relative).write_text(text)

    def services(self):
        old = os.environ["PATH"]; os.environ["PATH"] = self.path
        try:
            return ids.parse(ids.rc_files(self.image))
        finally:
            os.environ["PATH"] = old

    def test_normal_boot_files_only(self):
        got = self.services()
        self.assertEqual(sorted(got), ["ccci_fsd", "fuelgauged", "thermal"])
        self.assertEqual(got["fuelgauged"][:3], ["system", ["system"], None])           # not meta_init.rc's root
        self.assertEqual(got["ccci_fsd"][3], "/etc/init/hw/init.modem.rc")               # through the import

    def test_a_conflicting_duplicate_stops(self):
        self.put("etc/init/other.rc", "service thermal /vendor/bin/thermal\n    user root\n")
        with self.assertRaises(ids.Stock):
            self.services()

    def test_the_same_definition_twice_is_fine(self):
        self.put("etc/init/other.rc", "service thermal /vendor/bin/thermal\n    user system\n    group system\n")
        self.assertIn("thermal", self.services())


class Committed(unittest.TestCase):
    @unittest.skipUnless(IMAGE.is_file() and shutil.which("debugfs"), "needs the stock vendor image and debugfs")
    def test_the_table_is_the_stock_image(self):
        made = subprocess.run([sys.executable, "-I", str(HERE / "stock-identities.py"), "--image", str(IMAGE)],
                              capture_output=True, text=True, check=True).stdout
        self.assertEqual(made, TABLE.read_text(), "regenerate: stock-identities.py > " + str(TABLE.relative_to(ROOT)))

    def test_the_rows_android_as_reads(self):
        rows = [line.split("\t") for line in TABLE.read_text().splitlines() if not line.startswith("#")]
        self.assertGreater(len(rows), 100)
        by_name = {r[0]: r for r in rows}
        self.assertEqual(by_name["fuelgauged"][1:5], ["1000", "1000", "-", "-"])
        self.assertEqual(by_name["mnld"][1:5], ["1021", "1021", "3003,9998,1015,1028,1023,1000,1001,3010", "wake_alarm"])
        for r in rows:
            self.assertEqual(len(r), 8, r)


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class AndroidAs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="android-as-"); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        (base / "setpriv").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n'); (base / "setpriv").chmod(0o755)
        self.env = dict(os.environ, FLIP_SETPRIV=str(base / "setpriv"), FLIP_STOCK_IDENTITIES=str(TABLE),
                        FLIP_OUR_IDENTITIES=str(OURS), FLIP_EXTRA_GROUPS=str(EXTRA))

    def run_as(self, *args):
        return subprocess.run(["sh", str(ANDROID_AS), *args], env=self.env, capture_output=True, text=True, timeout=30)

    def test_setpriv_call(self):
        done = self.run_as("fuelgauged", "/vendor/bin/fuelgauged", "-x")
        self.assertEqual(done.stdout.split("\n")[:-1], ["--reuid=1000", "--regid=1000", "--clear-groups", "--inh-caps=-all",
                                                        "--ambient-caps=-all", "--bounding-set=-all", "/vendor/bin/fuelgauged", "-x"])
        done = self.run_as("mnld", "true")
        self.assertIn("--groups=3003,9998,1015,1028,1023,1000,1001,3010", done.stdout)
        self.assertIn("--ambient-caps=-all,+wake_alarm", done.stdout)

    def test_by_executable(self):
        done = self.run_as("/vendor/bin/volte_md_status", "true")              # stock wrote /system/vendor/bin/...
        self.assertIn("--reuid=1000", done.stdout); self.assertIn("--regid=1001", done.stdout)

    def test_an_executable_of_two_identities_is_refused(self):
        table = Path(self.tmp.name) / "table"
        table.write_text("a\t1000\t1000\t-\t-\tx\tr\t/vendor/bin/same\nb\t1001\t1001\t-\t-\tx\tr\t/vendor/bin/same\n")
        self.env["FLIP_STOCK_IDENTITIES"] = str(table)
        done = self.run_as("/vendor/bin/same", "true")
        self.assertEqual(done.returncode, 126); self.assertEqual(done.stdout, "")
        self.assertIn("--reuid=1000", self.run_as("a", "true").stdout)                # by name it is one

    def test_our_table(self):
        """A daemon of ours with no stock init file: its row in our-identities; a name in both tables is refused."""
        done = self.run_as("bluetoothd", "/usr/libexec/bluetooth/bluetoothd", "-n")
        self.assertEqual(done.stdout.split("\n")[:-1], ["--reuid=1002", "--regid=1002", "--groups=3001,3002,3011",
            "--inh-caps=-all,+net_admin,+net_bind_service", "--ambient-caps=-all,+net_admin,+net_bind_service",
            "--bounding-set=-all,+net_admin,+net_bind_service", "/usr/libexec/bluetooth/bluetoothd", "-n"])
        self.assertIn("--reuid=1002", self.run_as("/usr/libexec/bluetooth/bluetoothd", "true").stdout)   # by executable
        ours = Path(self.tmp.name) / "ours"
        ours.write_text("# c\nfuelgauged\t1000\t1000\t-\t-\tx\tours\t/usr/sbin/x\n")             # stock's name, same id
        self.env["FLIP_OUR_IDENTITIES"] = str(ours)
        done = self.run_as("fuelgauged", "true")
        self.assertEqual(done.returncode, 126); self.assertEqual(done.stdout, "")

    def test_our_rows(self):
        rows = [l.split("\t") for l in OURS.read_text().splitlines() if not l.startswith("#")]
        stock = {l.split("\t")[0] for l in TABLE.read_text().splitlines() if not l.startswith("#")}
        for row in rows:
            with self.subTest(row=row[0]):
                self.assertEqual(len(row), 8); self.assertNotIn(row[0], stock); self.assertTrue(row[6].startswith("ours: "))
                self.assertNotEqual(row[1], "0")                                       # never root: that needs no row

    def groups(self, *args):
        return [a for a in self.run_as(*args, "true").stdout.split("\n") if a.startswith("--groups=")]

    def test_extra_groups_only_for_the_listed(self):
        """extra-groups: the RIL, flip-mobiled and the audio HAL get flip-run (2900) after their own groups, by name or
        by executable; no other service gets any, whatever its groups."""
        self.assertEqual(self.groups("vendor.ril-daemon-mtk"), ["--groups=" + RIL_GROUPS + ",2900"])
        self.assertEqual(self.groups("/vendor/bin/hw/mtkfusionrild"), ["--groups=" + RIL_GROUPS + ",2900"])
        self.assertEqual(self.groups("flip-mobiled"), ["--groups=3010,1000,2900"])
        self.assertEqual(self.groups("vendor.audio-hal"), ["--groups=1006,1026,3003,1013,1031,3002,3001,3007,3010,1000,1015,2900"])
        for service in ("fuelgauged", "flip-ui", "bluetoothd", "mnld", "vendor.gsm0710muxd", "system_suspend"):
            with self.subTest(service=service):
                self.assertNotIn("2900", self.run_as(service, "true").stdout)
        self.assertEqual(self.run_as("fuelgauged", "true").stdout.split("\n")[2], "--clear-groups")   # none: still none

    def test_extra_groups_table(self):
        """A service of no groups gets just the extra one; a root service keeps root and gets it; a row that is not a
        number refuses the service it names (and only it); no table: no extra group at all, nothing refused."""
        extra = Path(self.tmp.name) / "extra"
        self.env["FLIP_EXTRA_GROUPS"] = str(extra)
        extra.write_text("# c\nfuelgauged\t2900\tx\nnvram_daemon\t2900\tx\nfuelgauged\t2901\tx\n")
        self.assertEqual(self.groups("fuelgauged"), ["--groups=2900,2901"])
        self.assertEqual(self.run_as("nvram_daemon", "/vendor/bin/nvram_daemon").stdout.split("\n")[:-1],
                         ["--regid=1000", "--groups=1001,1010,1005,1002,1013,2900", "/vendor/bin/nvram_daemon"])
        extra.write_text("fuelgauged\tflip-run\tx\n")
        done = self.run_as("fuelgauged", "true")
        self.assertEqual(done.returncode, 126); self.assertEqual(done.stdout, ""); self.assertIn("not started", done.stderr)
        self.assertEqual(self.groups("mnld"), ["--groups=3003,9998,1015,1028,1023,1000,1001,3010"])     # unlisted: runs
        extra.write_text("fuelgauged\t\tx\n")
        self.assertEqual(self.run_as("fuelgauged", "true").returncode, 126)
        extra.unlink()
        self.assertEqual(self.groups("vendor.ril-daemon-mtk"), ["--groups=" + RIL_GROUPS])
        if os.geteuid():                                                     # root reads it whatever its mode
            extra.write_text("fuelgauged\t2900\tx\n"); extra.chmod(0)
            self.assertEqual(self.run_as("fuelgauged", "true").returncode, 126)   # there but unreadable: refused

    def test_extra_group_rows(self):
        """Each row names one service of the identity tables with a single executable (so android-as finds the same
        service by name and by executable), the group flip-run of our-ids, which its row does not already hold."""
        ids = {r[0]: r for r in (l.split("\t") for l in OUR_IDS.read_text().splitlines() if l and not l.startswith("#"))}
        self.assertEqual(ids["flip-run"][1:], ["2900", "group"])
        identities = [l.split("\t") for t in (TABLE, OURS) for l in t.read_text().splitlines() if not l.startswith("#")]
        rows = [l.split("\t") for l in EXTRA.read_text().splitlines() if not l.startswith("#")]
        self.assertEqual(sorted(r[0] for r in rows), ["flip-mobiled", "vendor.audio-hal", "vendor.ril-daemon-mtk"])
        for row in rows:
            with self.subTest(service=row[0]):
                self.assertEqual(len(row), 3); self.assertEqual(row[1], "2900"); self.assertTrue(row[2].startswith("flip-run: "))
                own = [r for r in identities if r[0] == row[0]]
                self.assertEqual(len(own), 1)
                self.assertEqual(len([r for r in identities if r[7] == own[0][7]]), 1)
                self.assertNotIn(row[1], own[0][3].split(","))

    def test_unknown_service_is_refused(self):
        done = self.run_as("no.such.service", "true")
        self.assertEqual(done.returncode, 126); self.assertIn("not started", done.stderr); self.assertEqual(done.stdout, "")

    def test_root_service_runs_as_it_is(self):
        root = next(l.split("\t")[0] for l in TABLE.read_text().splitlines() if l.split("\t")[1:5] == ["0", "0", "-", "all"])
        done = self.run_as(root, "echo", "plain")
        self.assertEqual(done.stdout, "plain\n")

    def test_a_root_service_with_groups_gets_them(self):
        """nvram_daemon: root with all capabilities, group system and five more (found on the phone 2026-11-22: it
        ran with gid 0 and no groups, so what it made was root's group, not system's)."""
        done = self.run_as("nvram_daemon", "/vendor/bin/nvram_daemon")
        self.assertEqual(done.stdout.split("\n")[:-1], ["--regid=1000", "--groups=1001,1010,1005,1002,1013",
                                                        "/vendor/bin/nvram_daemon"])


class RunDirectory(unittest.TestCase):
    def test_the_ramdisk_mounts_run_for_flip_run(self):
        """/run is mounted once, by the ramdisk, root:flip-run 1775: tmpfs's default is 1777, and Debian's
        mount_run leaves a mounted /run as it is."""
        gid = next(l.split("\t")[1] for l in OUR_IDS.read_text().splitlines() if l.startswith("flip-run\t"))
        mounts = [l.strip() for l in INITRAMFS.read_text().splitlines() if re.match(r"\s*mount\b.*\s/run$", l)]
        self.assertEqual(mounts, ["mount -t tmpfs -o mode=1775,gid=%s tmpfs /run" % gid])


class AndroidIds(unittest.TestCase):
    """flip-android-ids: Android's ids as Debian users and groups aid_NAME (D-Bus refuses a uid it cannot name)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="android-ids-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "etc").mkdir(); (self.root / "usr/share/flip").mkdir(parents=True)
        (self.root / "usr/share/flip/android-ids").write_text(IDS.read_text())
        self.files = {"passwd": "root:x:0:0:root:/root:/bin/bash\n_apt:x:42:65534::/nonexistent:/usr/sbin/nologin\n",
                      "group": "root:x:0:\nbluetooth:x:104:\naudio:x:29:\n", "shadow": "root:!:20400:0:99999:7:::\n",
                      "gshadow": "root:*::\n"}
        for name, text in self.files.items():
            (self.root / "etc" / name).write_text(text)
        (self.root / "etc/shadow").chmod(0o640)

    def run_ids(self):
        return subprocess.run([sys.executable, "-I", str(ANDROID_IDS), str(self.root)], capture_output=True, text=True)

    def read(self, name):
        return (self.root / "etc" / name).read_text()

    def test_the_table_is_androids(self):
        made = subprocess.run([sys.executable, "-I", str(HERE / "stock-identities.py"), "--ids"], capture_output=True,
                              text=True, check=True).stdout
        self.assertEqual(made, IDS.read_text(), "regenerate: stock-identities.py --ids > " + str(IDS.relative_to(ROOT)))
        self.assertNotIn("\t0\n", made)                                               # root is Debian's

    def test_adds_every_id_once(self):
        self.assertEqual(self.run_ids().returncode, 0)
        count = len([l for l in IDS.read_text().splitlines() if not l.startswith("#")])
        passwd = self.read("passwd")
        self.assertIn("aid_bluetooth:x:1002:1002::/nonexistent:/usr/sbin/nologin\n", passwd)
        self.assertIn("aid_net_bt_admin:x:3001:\n", self.read("group"))
        self.assertIn("aid_bluetooth:!:::::::\n", self.read("shadow")); self.assertIn("aid_bluetooth:!::\n", self.read("gshadow"))
        self.assertTrue(passwd.startswith(self.files["passwd"]))                         # Debian's entries untouched
        self.assertEqual(passwd.count("\n"), 2 + count); self.assertEqual(self.read("group").count("\n"), 3 + count)
        self.assertEqual((self.root / "etc/shadow").stat().st_mode & 0o777, 0o640)        # mode kept
        before = {name: self.read(name) for name in self.files}
        self.assertEqual(self.run_ids().returncode, 0)                                   # again: nothing changes
        self.assertEqual({name: self.read(name) for name in self.files}, before)

    def test_our_own_ids_under_their_own_names(self):
        (self.root / "usr/share/flip/our-ids").write_text(OUR_IDS.read_text())
        self.assertEqual(self.run_ids().returncode, 0)
        self.assertIn("flip-ui:x:10100:10100::/nonexistent:/usr/sbin/nologin\n", self.read("passwd"))
        self.assertIn("flip-ui:x:10100:\n", self.read("group")); self.assertIn("flip-ui:!:::::::\n", self.read("shadow"))
        self.assertNotIn("aid_flip-ui", self.read("passwd"))

    def test_a_group_only_row(self):
        """our-ids "group" (flip-run): a group and its gshadow entry, no user; any other kind writes nothing."""
        ours = self.root / "usr/share/flip/our-ids"
        ours.write_text(OUR_IDS.read_text())
        self.assertEqual(self.run_ids().returncode, 0)
        self.assertIn("flip-run:x:2900:\n", self.read("group")); self.assertIn("flip-run:!::\n", self.read("gshadow"))
        self.assertNotIn("flip-run", self.read("passwd")); self.assertNotIn("flip-run", self.read("shadow"))
        self.assertNotIn("2900", self.read("passwd"))
        before = {name: self.read(name) for name in self.files}
        self.assertEqual(self.run_ids().returncode, 0)                                   # again: nothing changes
        self.assertEqual({name: self.read(name) for name in self.files}, before)
        ours.write_text("flip-other\t2901\tuser\n")
        done = self.run_ids()
        self.assertEqual(done.returncode, 1); self.assertIn("unknown kind", done.stderr)
        self.assertEqual({name: self.read(name) for name in self.files}, before)
        (self.root / "etc/group").write_text(self.files["group"] + "other:x:2900:\n")    # the number taken: refused
        ours.write_text(OUR_IDS.read_text())
        done = self.run_ids(); self.assertEqual(done.returncode, 1); self.assertIn("conflicts", done.stderr)

    def test_a_taken_id_or_name_writes_nothing(self):
        for name, text in (("passwd", "user:x:1000:1000::/home/user:/bin/bash\n"), ("group", "aid_radio:x:5000:\n")):
            with self.subTest(name=name):
                (self.root / "etc" / name).write_text(self.files[name] + text)
                done = self.run_ids()
                self.assertEqual(done.returncode, 1); self.assertIn("conflicts", done.stderr)
                self.assertNotIn("aid_", self.read("passwd" if name == "group" else "group"))
                (self.root / "etc" / name).write_text(self.files[name])


class Owners(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="stock-owners-build-")
        cls.apply = str(Path(cls.build.name) / "flip-stock-owners")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.apply, str(APPLIER)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def test_final_owner_and_mode_in_stock_order(self):
        system = ("on boot\n    chown system system /sys/a\n    chmod 0640 /sys/a\n"
                  "on init\n    chown radio wakelock /sys/power/wake_lock\n    chmod 0660 /sys/power/wake_lock\n"
                  "on property:x=1\n    chown root root /sys/power/wake_lock\n"
                  "on early-init\n    chown root root /sys/a\n    chown shell /proc/b\n    chown system system /dev/c\n")
        vendor = "on post-fs\n    chmod 0444 /sys/a\n"
        ops, conditional = owners.operations([("sys", system), ("vendor", vendor)])
        got = owners.final(ops)
        self.assertEqual(got["/sys/power/wake_lock"][:3], ["1001", "3010", "0660"])     # the property line is not run
        self.assertEqual(got["/sys/a"][:4], ["1000", "1000", "0640", "boot"])           # boot comes after post-fs
        self.assertEqual(got["/proc/b"][:3], ["2000", "-", "-"])                         # owner only
        self.assertNotIn("/dev/c", got)                                                 # mdev's
        self.assertEqual(len(conditional), 1)
        with self.assertRaises(owners.Stock):
            owners.final(owners.operations([("x", "on boot\n    chown nosuch nosuch /sys/z\n")])[0])

    @unittest.skipUnless(IMAGE.is_file() and (ROOT / "stock/system/system.img").is_file() and shutil.which("debugfs"),
                         "needs the stock images and debugfs")
    def test_the_table_is_the_stock_images(self):
        made = subprocess.run([sys.executable, "-I", str(HERE / "stock-owners.py")], capture_output=True, text=True, check=True).stdout
        self.assertEqual(made, OWNERS.read_text(), "regenerate: stock-owners.py > " + str(OWNERS.relative_to(ROOT)))

    def test_apply(self):
        with tempfile.TemporaryDirectory(prefix="stock-owners-") as tmp:
            root = Path(tmp); (root / "sys/power").mkdir(parents=True)
            (root / "sys/power/wake_lock").write_text(""); (root / "sys/power/wake_lock").chmod(0o644)
            table = root / "table"
            table.write_text("# c\n/sys/power/wake_lock\t-\t-\t0660\tinit\tx\n/sys/absent\t1000\t1000\t0640\tboot\tx\n")
            done = subprocess.run([self.apply], env=dict(os.environ, FLIP_ROOT=tmp, FLIP_STOCK_OWNERS=str(table)),
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((root / "sys/power/wake_lock").stat().st_mode & 0o777, 0o660)
            self.assertEqual((root / "run/flip/stock-owners").read_text(), "applied 1 absent 1 refused 0 failed 0\n")
            (root / "dev/binderfs").mkdir(parents=True); (root / "dev/binderfs/vndbinder").write_text("")
            table.write_text("/dev/binderfs/vndbinder\t-\t-\t0666\tinit\tx\n/sys/power/wake_lock\t-\t-\t0600\tinit\tx\n")
            done = subprocess.run([self.apply, "/dev/binderfs"],
                                  env=dict(os.environ, FLIP_ROOT=tmp, FLIP_STOCK_OWNERS=str(table)), capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((root / "dev/binderfs/vndbinder").stat().st_mode & 0o777, 0o666)
            self.assertEqual((root / "sys/power/wake_lock").stat().st_mode & 0o777, 0o660)        # outside: untouched
            self.assertEqual((root / "run/flip/stock-owners.binderfs").read_text(), "applied 1 absent 0 refused 0 failed 0\n")

    def test_the_outcome_is_never_written_through_a_link(self):
        """/run/flip/stock-owners: /run/flip is the radio's folder too, so the outcome is root's own file
        (flip-run-file.h): a link planted there is replaced and what it named is untouched."""
        with tempfile.TemporaryDirectory(prefix="stock-owners-") as tmp:
            root = Path(tmp); (root / "run/flip").mkdir(parents=True)
            target = root / "elsewhere"; target.write_text("precious\n")
            (root / "run/flip/stock-owners").symlink_to(target)
            table = root / "table"; table.write_text("/sys/absent\t1000\t1000\t0640\tboot\tx\n")
            done = subprocess.run([self.apply], env=dict(os.environ, FLIP_ROOT=tmp, FLIP_STOCK_OWNERS=str(table)),
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((root / "run/flip/stock-owners").is_symlink())
            self.assertEqual((root / "run/flip/stock-owners").read_text(), "applied 0 absent 1 refused 0 failed 0\n")
            self.assertEqual(target.read_text(), "precious\n")

    @unittest.skipIf(os.geteuid() == 0, "as root nothing is refused")
    def test_a_refusal_is_counted_not_failed(self):
        with tempfile.TemporaryDirectory(prefix="stock-owners-") as tmp:
            root = Path(tmp); (root / "sys").mkdir(); (root / "sys/x").write_text("")
            table = root / "table"; table.write_text("/sys/x\t0\t0\t-\tinit\tx\n")          # giving it to root: EPERM
            done = subprocess.run([self.apply], env=dict(os.environ, FLIP_ROOT=tmp, FLIP_STOCK_OWNERS=str(table)),
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr); self.assertIn("refused by the kernel", done.stderr)
            self.assertEqual((root / "run/flip/stock-owners").read_text(), "applied 0 absent 0 refused 1 failed 0\n")


if __name__ == "__main__":
    unittest.main()
