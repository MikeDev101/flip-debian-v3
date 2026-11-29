"""The stock bionic libc's own __system_property_set, under qemu-arm, against the host-built property service.

Stock init publishes ro.property_service.version=2; bionic reads it (through libpropshim here) once per process and
otherwise falls back to the old fixed 32+92-byte message, which cannot carry a name of 32 bytes or more (the set
fails inside the caller and never reaches the service) and ignores the service's answer. Needs the extracted stock
runtime (build/android-rt), clang, qemu-arm and bwrap; skipped without them.
docs/platform/persistent-properties.md"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_vendor_log_floor_arm import BIONIC, HOST, ROOT, RT, STOCK_RUNTIME, bionic_library  # noqa: E402
from test_persist_props import boot_load  # noqa: E402

AIRPLANE = 'persist.vendor.radio.airplane.mode.on'     # 37 bytes: the radio adapter's set (rild-flight.h)


@unittest.skipUnless(STOCK_RUNTIME, 'stock runtime, clang, qemu-arm or bwrap missing')
class StockPropertySet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-propset-arm-')
        build = Path(cls.build.name)
        cls.propshim, cls.probe, cls.shim = build/'libpropshim.so', build/'libpropsetprobe.so', build/'shim'
        bionic_library(ROOT/'build/tools/propshim.c', cls.propshim, BIONIC/'libc.so')
        bionic_library(ROOT/'tests/property_set_probe.c', cls.probe, BIONIC/'libc.so')
        subprocess.run(['cc', '-O1', '-g', '-fsanitize=address,undefined', '-Wall', '-Wextra', '-Werror',
                        '-o', str(cls.shim), str(ROOT/'build/tools/android-shim.c')], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-propset-')     # short: socket paths are bounded
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('system', 'apex', 'vendor'):
            (self.root/name).symlink_to(RT/name)
        (self.root/'run').mkdir(); (self.root/'etc').mkdir(); (self.root/'var').mkdir()
        self.props, self.saved, self.sockets = self.root/'run/android-props', self.root/'var/persist', self.root/'s'
        self.props.write_text('ro.hardware=mt6739\n')                 # flip-android's runtime store at boot
        (self.root/'etc/android-props.defaults').write_text('ro.vendor.example=1\n')
        self.process = None
        self.start()

    def start(self):
        self.log = self.root/f'shim-{time.monotonic_ns()}.log'
        with self.log.open('wb') as log:
            self.process = subprocess.Popen([self.shim, self.sockets, self.props], stdout=log, stderr=log,
                                            env=dict(os.environ, FLIP_PERSIST_PROPS=str(self.saved)))
        process = self.process
        self.addCleanup(lambda: process.poll() is None and (process.terminate(), process.wait(timeout=3)))
        end = time.monotonic() + 3
        while not (self.sockets/'property_service').exists():
            self.assertIsNone(process.poll()); self.assertLess(time.monotonic(), end); time.sleep(.01)

    def stop(self):
        self.process.terminate(); self.process.wait(timeout=3)

    def stock(self, key, value=None):
        """(result of the stock libc's set, then what its get answers); the set is skipped without a value."""
        env = dict(os.environ, LD_PRELOAD=f'{self.propshim}:{self.probe}', LD_LIBRARY_PATH='/system/lib:/vendor/lib',
                   FLIP_TEST_SOCKETS=str(self.sockets), FLIP_TEST_KEY=key)
        if value is not None: env['FLIP_TEST_VALUE'] = value
        result = subprocess.run(['bwrap', '--unshare-pid', '--die-with-parent', '--dev-bind', '/', '/',
                                 'qemu-arm', '-L', str(self.root), str(self.root/HOST.lstrip('/'))],
                                env=env, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        fields = dict(field.split('=', 1) for field in result.stdout.decode().split())
        return int(fields['set']), fields['get']

    def values(self):
        return dict(line.split('=', 1) for line in self.props.read_text().splitlines())

    def test_a_long_name_set_by_the_stock_libc_reaches_the_service(self):
        self.assertEqual(self.stock(AIRPLANE, 'true'), (0, 'true'))
        self.assertEqual(self.values()[AIRPLANE], 'true')
        self.assertEqual(self.stock(AIRPLANE, 'false'), (0, 'false'))
        self.assertEqual(self.stock('vendor.ril.ecc.service.category.list.1', '911'), (0, '911'))
        self.stop()
        self.assertNotIn(b'old property service protocol', self.log.read_bytes())   # bionic's fallback warning

    def test_a_refusal_reaches_the_caller(self):
        self.assertEqual(self.stock('vendor.bad=name', 'x')[0], -1)       # refused by the service (0x10)
        self.assertEqual(self.stock('vendor.limit', 'v'*91), (0, 'v'*91))
        self.assertEqual(self.stock('vendor.limit', 'v'*92)[0], -1)       # stock libc's own value bound
        self.assertEqual(self.values()['vendor.limit'], 'v'*91)
        self.assertNotIn('vendor.bad=name', self.props.read_text())

    def test_a_persist_set_by_the_stock_libc_survives_a_reboot(self):
        self.assertEqual(self.stock(AIRPLANE, 'true'), (0, 'true'))
        self.assertIn(f'{AIRPLANE}=true\n', self.saved.read_text())
        self.stop()
        self.props.write_text('ro.hardware=mt6739\n')                 # tmpfs is empty again after a reboot
        boot_load(self.saved, self.props)                             # flip-android, before any vendor service
        self.start()
        self.assertEqual(self.stock(AIRPLANE), (-2, 'true'))
        self.assertEqual(self.values()['ro.property_service.version'], '2')

    def test_the_service_refuses_to_start_without_its_store(self):
        self.stop()
        (self.sockets/'property_service').unlink()
        self.props.unlink(); self.props.mkdir()                       # nothing can be published there
        result = subprocess.run([self.shim, self.sockets, self.props], capture_output=True, timeout=5,
                                env=dict(os.environ, FLIP_PERSIST_PROPS=str(self.saved)))
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.sockets/'property_service').exists())


if __name__ == '__main__':
    unittest.main()
