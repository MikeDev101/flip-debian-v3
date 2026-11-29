"""Property service keeps runtime persist.* writes for the next boot: only on change, private, atomic, bounded;
flip-android loads them once per boot before vendor services.  python3 -I tests/test_persist_props.py"""
import os
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or Path(__file__).resolve().parents[1])
SHIM = ROOT / "build/tools/android-shim.c"
INIT = ROOT / "build/rootfs-overlay/etc/init.d/flip-android"


PERSIST_DIR = "run_dir /var/lib/flip/persist 00700 0:0"     # flip-android makes the folder root's 0700 (run_dir)


def persist_block(end, saved, props, pack=None, folder="true"):
    """flip-android's lines from the persist folder's run_dir up to END, the paths swapped for the test's and the
    folder step replaced by FOLDER (true: made; false: refused, a link or not root's)."""
    text = INIT.read_text()
    start = text.index("\tif " + PERSIST_DIR)
    block = text[start:text.index(end, start) + (len(end) if end == "\tfi\n" else 0)]
    block = block.replace(PERSIST_DIR, folder).replace("/var/lib/flip/persist/props", str(saved)) \
                 .replace("/run/android-props", str(props))
    return block.replace("/etc/flip/carrier-pack.props", str(pack)) if pack else block


def boot_load(saved, props, folder="true"):
    """flip-android's own boot step that loads the saved persist.* values into the runtime store."""
    subprocess.run(["sh", "-c", persist_block("\tfi\n", saved, props, folder=folder)], check=True)


class Persist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-persist-build-")
        cls.binary = Path(cls.build.name) / "shim"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.binary), str(SHIM)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-persist-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.props, self.sockets, self.saved = root / "props", root / "sockets", root / "persist-props"
        self.props.write_text("ro.hardware=mt6739\n")

    def start(self, saved=None):
        env = dict(os.environ, FLIP_PERSIST_PROPS=str(saved or self.saved))
        process = subprocess.Popen([self.binary, self.sockets, self.props], stdout=subprocess.DEVNULL, env=env)
        self.process = process
        self.addCleanup(lambda: (process.terminate(), process.wait(timeout=3)))
        end = time.monotonic() + 3
        while not (self.sockets / "property_service").exists():
            self.assertIsNone(process.poll()); self.assertLess(time.monotonic(), end); time.sleep(.01)

    def start_again(self):
        self.process.terminate(); self.process.wait(timeout=3)
        for name in ("property_service", "vendor_stdio"):
            (self.sockets / name).unlink(missing_ok=True)
        self.start()

    def start_again_with(self, saved):
        self.process.terminate(); self.process.wait(timeout=3)
        for name in ("property_service", "vendor_stdio"):
            (self.sockets / name).unlink(missing_ok=True)
        self.start(saved=saved)

    def setprop(self, key, value):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2); client.connect(str(self.sockets / "property_service"))
            key, value = key.encode(), value.encode()
            client.sendall(struct.pack("<II", 0x20001, len(key)) + key + struct.pack("<I", len(value)) + value)
            return struct.unpack("<I", client.recv(4))[0]

    def test_only_persist_keys_are_saved_and_the_last_value_wins(self):
        self.start()
        self.assertEqual(self.setprop("vendor.ril.state", "1"), 0)
        self.assertFalse(self.saved.exists())
        self.assertEqual(self.setprop("persist.vendor.radio.airplane.mode.on", "true"), 0)
        self.assertEqual(self.setprop("persist.vendor.radio.volte_state", "1"), 0)
        self.assertEqual(self.setprop("persist.vendor.radio.airplane.mode.on", "false"), 0)
        self.assertEqual(sorted(self.saved.read_text().split()),
                         ["persist.vendor.radio.airplane.mode.on=false", "persist.vendor.radio.volte_state=1"])

    def test_the_lock_is_never_opened_through_a_link(self):
        """The property file's lock (/run/android-props.lock) is root's own file (flip-run-file.h): a link
        planted there is replaced, what it named is untouched, and the property is still set."""
        target = Path(self.tmp.name) / "elsewhere"; target.write_text("precious\n")
        lock = Path(str(self.props) + ".lock"); lock.symlink_to(target)
        self.start()
        self.assertEqual(self.setprop("vendor.ril.state", "1"), 0)
        self.assertIn("vendor.ril.state=1", self.props.read_text())
        self.assertFalse(lock.is_symlink()); self.assertTrue(lock.is_file())
        self.assertEqual(target.read_text(), "precious\n")

    def test_unchanged_value_does_not_rewrite_the_file(self):
        self.start()
        self.setprop("persist.vendor.radio.simswitch", "1")
        before = self.saved.stat().st_ino
        for _ in range(20): self.assertEqual(self.setprop("persist.vendor.radio.simswitch", "1"), 0)
        self.assertEqual(self.saved.stat().st_ino, before)            # atomic rename would change the inode
        self.setprop("persist.vendor.radio.simswitch", "2")
        self.assertNotEqual(self.saved.stat().st_ino, before)

    def test_volatile_and_debug_keys_are_not_saved(self):
        self.start()
        for key in ("persist.vendor.radio.dumpobjtree", "persist.vendor.radio.mtk_data_type",
                    "persist.vendor.radio.fd.off.counter", "persist.vendor.logmuch"):
            self.assertEqual(self.setprop(key, "1"), 0)
        self.assertFalse(self.saved.exists())
        self.assertIn("persist.vendor.logmuch=1", self.props.read_text())   # still set for this boot

    def test_unwritable_store_never_fails_the_setprop(self):
        self.start(saved=Path(self.tmp.name) / "missing-directory" / "persist-props")
        self.assertEqual(self.setprop("persist.vendor.radio.volte_state", "1"), 0)
        self.assertIn("persist.vendor.radio.volte_state=1", self.props.read_text())

    def test_a_value_that_could_not_be_kept_is_visible_not_silent(self):
        self.start()
        self.assertEqual(self.setprop("persist.vendor.test.kept", "1"), 0)
        self.assertNotIn("flip.persist.unsaved", self.props.read_text())           # nothing to report
        self.assertEqual(self.setprop("persist.vendor.test.long", "v" * 129), 0)   # too long to keep
        self.assertIn("flip.persist.unsaved=1\n", self.props.read_text())
        self.assertIn("flip.persist.unsaved.last=persist.vendor.test.long\n", self.props.read_text())
        self.assertNotIn("v" * 129 + "\n", self.props.read_text().split("flip.persist.unsaved.last=")[1])   # names only
        for i in range(70): self.setprop(f"persist.vendor.test.k{i:02d}", "1")       # beyond the 64-key bound
        text = self.props.read_text()
        self.assertIn("flip.persist.unsaved.last=persist.vendor.test.k69\n", text)
        count = int(text.split("flip.persist.unsaved=")[-1].split()[0])
        self.assertGreaterEqual(count, 2)
        self.start_again_with(Path(self.tmp.name) / "missing-directory" / "persist-props")   # storage refuses the write
        self.assertEqual(self.setprop("persist.vendor.test.kept", "2"), 0)         # the setprop itself still works
        text = self.props.read_text(); count = 0                                   # the count restarts with the service
        self.assertIn("flip.persist.unsaved.last=persist.vendor.test.kept\n", text)
        self.assertGreater(int(text.split("flip.persist.unsaved=")[-1].split()[0]), count)
        before = int(self.props.read_text().split("flip.persist.unsaved=")[-1].split()[0])
        self.assertEqual(self.setprop("persist.vendor.test.kept", "3"), 0)         # one failure counts once: no feedback loop
        self.assertEqual(int(self.props.read_text().split("flip.persist.unsaved=")[-1].split()[0]), before + 1)
        self.assertEqual(self.setprop("persist." + "n" * 120, "1"), 0)             # a name over the bound is reported cut
        last = self.props.read_text().split("flip.persist.unsaved.last=")[-1].split("\n")[0]
        self.assertEqual(last, ("persist." + "n" * 120)[:96])
        self.assertEqual(self.setprop("flip.persist.unsaved", "0"), 0)             # the report keys themselves are ordinary
        self.assertEqual(self.setprop("persist.vendor.radio.dump.x", "1"), 0)       # deliberately not kept: not a failure
        self.assertNotIn("flip.persist.unsaved.last=persist.vendor.radio.dump.x", self.props.read_text())
        self.assertFalse(self.saved.exists() and "flip.persist" in self.saved.read_text())   # never written to the saved file

    def test_store_is_private_and_leaves_no_temporary_files(self):
        self.start()
        self.setprop("persist.vendor.radio.ls1icid", "8901000000000000001")
        self.assertEqual(self.saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.props.stat().st_mode & 0o777, 0o644)          # the runtime store is unchanged
        leftovers = [p.name for p in self.saved.parent.iterdir() if p.name.startswith("persist-props.") and p.name != "persist-props.lock"]
        self.assertEqual(leftovers, [])

    def test_storage_is_bounded_in_keys_and_sizes(self):
        self.start()
        for i in range(70): self.assertEqual(self.setprop(f"persist.vendor.test.k{i:02d}", str(i)), 0)
        keys = [line.split("=")[0] for line in self.saved.read_text().splitlines()]
        self.assertEqual(len(keys), 64)                                     # new keys beyond the bound are not stored
        self.assertIn("persist.vendor.test.k63", keys); self.assertNotIn("persist.vendor.test.k64", keys)
        self.assertEqual(self.setprop("persist.vendor.test.k00", "changed"), 0)   # an existing key still updates
        self.assertIn("persist.vendor.test.k00=changed", self.saved.read_text())
        self.assertEqual(self.setprop("persist.vendor.test.k01", "v" * 129), 0)   # oversize value: runtime only
        self.assertIn("persist.vendor.test.k01=1\n", self.saved.read_text())
        self.assertEqual(self.setprop("persist." + "n" * 100, "1"), 0)             # oversize name: runtime only
        self.assertLess(self.saved.stat().st_size, 16384)
        self.assertIn("persist.vendor.test.k69=69", self.props.read_text())       # every set still reaches this boot

    def test_values_survive_a_restart_of_the_service(self):
        self.start()
        self.setprop("persist.vendor.radio.airplane.mode.on", "true")
        before = self.saved.read_bytes()
        self.start_again()
        self.assertEqual(self.setprop("persist.vendor.radio.airplane.mode.on", "true"), 0)
        self.assertEqual(self.saved.read_bytes(), before)

    def test_boot_loader_loads_once_and_ignores_junk(self):
        root = Path(self.tmp.name)
        saved, props = root / "var/persist-props", root / "run-props"
        saved.parent.mkdir()
        saved.write_text("persist.vendor.radio.volte_state=1\nro.secure=0\ngarbage line\n"
                         "persist.bad key=1\npersist.vendor.too.long=" + "v" * 129 + "\n"
                         "persist.vendor.radio.airplane.mode.on=true\n")
        props.write_text("ro.hardware=mt6739\n")
        for _ in range(2): boot_load(saved, props)
        self.assertEqual(props.read_text().splitlines(),
                         ["ro.hardware=mt6739", "persist.vendor.radio.volte_state=1",
                          "persist.vendor.radio.airplane.mode.on=true", "flip.persist.loaded=1"])

    def test_a_refused_persist_folder_loads_nothing(self):
        # run_dir refuses a link or a folder not root's in place of persist/: its props file is never read
        root = Path(self.tmp.name)
        saved, props = root / "saved", root / "run-props"
        saved.write_text("persist.vendor.radio.volte_state=1\n"); props.write_text("ro.hardware=mt6739\n")
        boot_load(saved, props, folder="false")
        self.assertEqual(props.read_text(), "ro.hardware=mt6739\n")

    def test_selected_pack_overrides_saved_old_operator_once_per_boot(self):
        root=Path(self.tmp.name);saved=root/'saved';pack=root/'carrier-pack.props'
        saved.write_text('persist.vendor.mtk_usp_md_sbp_code=8\npersist.vendor.operator.optr=OP08\n')
        pack.write_text('persist.vendor.mtk_usp_md_sbp_code=12\npersist.vendor.operator.optr=OP12\n')
        block=persist_block('\tpgrep -x android-shim',saved,self.props,pack)
        subprocess.run(['sh','-c',block],check=True)
        values=dict(line.split('=',1) for line in self.props.read_text().splitlines())
        self.assertEqual(values['persist.vendor.operator.optr'],'OP12')
        self.assertEqual(values['persist.vendor.mtk_usp_md_sbp_code'],'12')
        with self.props.open('a') as stream:stream.write('persist.vendor.operator.optr=OP00\n')
        subprocess.run(['sh','-c',block],check=True)
        values=dict(line.split('=',1) for line in self.props.read_text().splitlines())
        self.assertEqual(values['persist.vendor.operator.optr'],'OP00')
        self.assertEqual(self.props.read_text().count('flip.carrier.pack.loaded=1'),1)


if __name__ == "__main__":
    unittest.main()
