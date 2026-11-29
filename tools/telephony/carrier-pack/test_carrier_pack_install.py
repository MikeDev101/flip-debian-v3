"""The image and the live deploy install the operator-pack switcher with every stock table it reads.
python3 -I tools/telephony/carrier-pack/test_carrier_pack_install.py   (installation must not execute the switcher)"""
import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = (ROOT / "tools/install/manifest.txt").read_text()
_spec = importlib.util.spec_from_file_location("flip_install", ROOT / "tools/install/install.py")
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)


class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="flip-pack-install-")
        cls.root = Path(cls.tmp.name)
        # What the image and a deploy install (tools/install/manifest.txt), staged into a private root.
        install.stage(cls.root, install.plan(ROOT, want=lambda dest: "carrier-pack" in dest or "carrier_pack" in dest))
        cls.tool = cls.root / "usr/local/sbin/flip-carrier-pack"
        cls.data = cls.root / "usr/local/share/flip/carrier-pack"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def select(self, mccmnc):
        return subprocess.run(["sh", str(self.tool), "select", mccmnc], capture_output=True, text=True,
                              env=dict(os.environ, FLIP_CARRIER_DATA=str(self.data))).stdout

    def test_tool_and_every_table_it_reads_are_installed(self):
        self.assertTrue(os.access(self.tool, os.X_OK))
        self.assertEqual(self.tool.read_bytes(), (ROOT / "tools/telephony/flip-carrier-pack").read_bytes())
        default = re.search(r'DATA=\$\{FLIP_CARRIER_DATA:-([^}]+)\}', self.tool.read_text()).group(1)
        self.assertEqual(default, "/usr/local/share/flip/carrier-pack")          # where the image puts the tables
        source = sorted(p.name for p in (ROOT / "tools/telephony/data").glob("*") if p.name.startswith(("usp-", "operator_map")))
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), source)
        for pack in re.findall(r"usp-content-(OP\d+)\.txt", " ".join(source)):
            self.assertTrue((self.data / f"usp-content-{pack}.txt").stat().st_size > 0)

    def test_selection_is_data_driven_for_every_operator_family(self):
        self.assertIn("persist.vendor.operator.optr=OP12", self.select("311480"))    # Verizon network
        self.assertIn("persist.vendor.operator.optr=OP07", self.select("310410"))    # AT&T
        self.assertIn("persist.vendor.operator.optr=OP08", self.select("310260"))    # T-Mobile
        open_market = self.select("23415")                                           # no shipped pack: open market
        self.assertIn("OP00", open_market.splitlines()[0]); self.assertIn("persist.vendor.mtk_usp_md_sbp_code=0", open_market)

    def test_installation_never_executes_the_switcher_or_hardcodes_a_sim(self):
        # Startup uses the bounded coordinator. Installation stays free of live modem effects: the overlay's
        # library was copied above, and the manifest only copies (never a gen or run line for the pack).
        self.assertEqual((self.root/'usr/local/lib/flip/carrier_pack.py').read_bytes(),
                         (ROOT/'build/rootfs-overlay/usr/local/lib/flip/carrier_pack.py').read_bytes())
        for line in MANIFEST.splitlines():
            if 'carrier-pack' in line and line.startswith(('file ', 'tree ', 'gen ', 'run ')):
                self.assertIsNone(re.search(r'\b31\d{3,4}\b|OP12',line),line)
                self.assertTrue(line.startswith('file '),line)    # copies only

    def test_live_deploy_copies_the_same_files(self):
        # One list for both: tools/install/test_install.py proves neither script keeps its own.
        for script in ("build/configure-rootfs.sh", "tools/flip-deploy.sh"):
            self.assertRegex((ROOT / script).read_text(), r'("\$M"|install/install\.py") stage ')


if __name__ == "__main__":
    unittest.main()
