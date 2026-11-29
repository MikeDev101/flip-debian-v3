#!/usr/bin/python3 -B
"""Host tests of gnss-assisted.c: the real probe built for ARM runs under qemu with a fake gps.default.so (ARM)
that records every call. Proves the AGPS-RIL calls use the verified slots (0x14 network state, 0x18 availability)
with stock argument types, that UTC is injected at start, that nothing changes without FLIP_GNSS_ASSIST, and that
a missing or wrong extension is reported, never fatal."""
import os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CC, SYSROOT = "arm-linux-gnueabihf-gcc", "/usr/arm-linux-gnueabihf"
SOURCE = Path(os.environ.get("GNSS_PROBE_SOURCE", HERE / "gnss-assisted.c"))


@unittest.skipUnless(shutil.which(CC) and shutil.which("qemu-arm") and Path(SYSROOT).is_dir(), "ARM toolchain or qemu missing")
class Assisted(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gnss-")
        d = Path(cls.tmp.name)
        subprocess.run([CC, "-shared", "-fPIC", "-O1", "-Wall", "-o", str(d / "fake.so"), str(HERE / "fake_gps_module.c")], check=True)
        subprocess.run([CC, "-O1", "-Wall", "-DFLIP_GNSS_HOST_TEST", "-o", str(d / "probe"), str(SOURCE), "-ldl", "-lpthread"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_probe(self, **env):
        d = Path(self.tmp.name); log = d / ("log-%d" % len(os.listdir(d)))
        e = dict(os.environ, FLIP_GNSS_MODULE_TEST=str(d / "fake.so"), FAKE_GPS_LOG=str(log), FLIP_GNSS_ACTIVE="1", FLIP_GNSS_DURATION="1")
        e.update({k: str(v) for k, v in env.items()})
        out = subprocess.run(["qemu-arm", "-L", SYSROOT, str(d / "probe")], env=e, capture_output=True, text=True, timeout=60)
        return out, (log.read_text().splitlines() if log.exists() else [])

    def test_standalone_unchanged(self):
        out, log = self.run_probe()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse([l for l in log if l.startswith(("extension", "ril_", "network_", "inject_time"))], log)
        self.assertIn("mode 0", log)

    def test_assisted_sends_time_then_availability_then_state(self):
        out, log = self.run_probe(FLIP_GNSS_ASSIST=1, FLIP_GNSS_IFACE="lo", FLIP_GNSS_APN="test.apn", FLIP_GNSS_CONNECTED=1)
        self.assertEqual(out.returncode, 0, out.stderr)
        order = [l.split()[0] for l in log if l.split()[0] in ("inject_time", "ril_init", "network_availability", "network_state")]
        self.assertEqual(order, ["inject_time", "ril_init", "network_availability", "network_state"], log)
        self.assertIn("inject_time sane=1 unc=2000", log)
        self.assertIn("ril_init fns=1", log)
        self.assertIn("setid_requests=1 refloc_requests=1", out.stdout)
        self.assertIn("network_availability available=1 apn=test.apn", log)
        index = int(subprocess.run(["cat", "/sys/class/net/lo/ifindex"], capture_output=True, text=True).stdout)
        self.assertIn("network_state handle=%d connected=1 caps=2 apn=test.apn" % index, log)
        self.assertFalse([l for l in log if l.startswith("WRONG")], log)
        self.assertIn("assist=sent connected=1 capabilities=2", out.stdout)

    def test_roaming_and_unmetered_flags(self):
        _, log = self.run_probe(FLIP_GNSS_ASSIST=1, FLIP_GNSS_IFACE="lo", FLIP_GNSS_CONNECTED=1, FLIP_GNSS_ROAMING=1)
        self.assertTrue([l for l in log if l.startswith("network_state") and " caps=0 " in l], log)
        _, log = self.run_probe(FLIP_GNSS_ASSIST=1, FLIP_GNSS_IFACE="lo", FLIP_GNSS_CONNECTED=1, FLIP_GNSS_UNMETERED=1)
        self.assertTrue([l for l in log if l.startswith("network_state") and " caps=3 " in l], log)

    def test_disconnected_or_no_interface(self):
        _, log = self.run_probe(FLIP_GNSS_ASSIST=1, FLIP_GNSS_IFACE="lo", FLIP_GNSS_CONNECTED=0)
        self.assertTrue([l for l in log if l.startswith("network_state") and "connected=0" in l], log)
        _, log = self.run_probe(FLIP_GNSS_ASSIST=1, FLIP_GNSS_IFACE="no-such-if", FLIP_GNSS_CONNECTED=1)
        self.assertTrue([l for l in log if l.startswith("network_state handle=0 connected=0")], log)

    def test_missing_or_wrong_extension_is_reported_not_fatal(self):
        out, log = self.run_probe(FLIP_GNSS_ASSIST=1, FAKE_GPS_RIL="missing")
        self.assertEqual(out.returncode, 0); self.assertIn("assist=no_agps_ril", out.stdout); self.assertIn("start", log)
        out, log = self.run_probe(FLIP_GNSS_ASSIST=1, FAKE_GPS_RIL="badsize")
        self.assertEqual(out.returncode, 0); self.assertIn("assist=agps_ril_size_24", out.stdout)
        self.assertFalse([l for l in log if l.startswith(("ril_", "network_"))], log)
        out, log = self.run_probe(FLIP_GNSS_ASSIST=1, FAKE_GPS_RIL="missing-state")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("assist=agps_ril_incomplete", out.stdout)
        self.assertIn("start", log)

    def test_outdoor_duration_and_invalid_bounds(self):
        out, log = self.run_probe(FLIP_GNSS_DURATION=900, FAKE_GPS_FIX=1)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("fix_callbacks=1", out.stdout)
        self.assertIn("cleanup", log)
        for duration in ("", "0", "-1", "901", "3x"):
            with self.subTest(duration=duration):
                out, log = self.run_probe(FLIP_GNSS_DURATION=duration)
                self.assertEqual(out.returncode, 7, out.stderr)
                self.assertNotIn("start", log)


if __name__ == "__main__":
    unittest.main(verbosity=1)
