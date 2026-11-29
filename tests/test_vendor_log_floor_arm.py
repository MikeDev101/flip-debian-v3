"""The stock liblog itself, under qemu-arm, with libpropshim answering its level keys: what reaches the collector.

A record below the collector's level (flip.debug.log_level, default W) must not be sent at all: every one sent
wakes android-shim, which then drops it. Needs the extracted stock runtime (build/android-rt), clang,
qemu-arm and bwrap (32-bit bionic aborts above pid 65535, so the probe runs in its own pid namespace); skipped
without them."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RT = ROOT/'build/android-rt'
BIONIC = RT/'apex/com.android.runtime/lib/bionic'
HOST = '/vendor/bin/muxreport'           # any small stock executable: the probe runs and exits before its main


def bionic_library(source, output, *libraries):
    subprocess.run(['clang', '--target=armv7a-linux-androideabi30', '-O2', '-fPIC', '-shared', '-nostdlib',
                    '-fno-stack-protector', '-ffreestanding', '-fuse-ld=lld', '-Wall', '-Wextra', '-Werror',
                    '-Wl,-soname,' + output.name, '-o', str(output), str(source), *map(str, libraries)], check=True)


STOCK_RUNTIME = bool((RT/'system/lib/liblog.so').exists() and (RT/HOST.lstrip('/')).exists() and
                     shutil.which('clang') and shutil.which('qemu-arm') and shutil.which('bwrap'))


@unittest.skipUnless(STOCK_RUNTIME, 'stock runtime, clang, qemu-arm or bwrap missing')
class StockLiblogFloor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-log-floor-arm-')
        build = Path(cls.build.name)
        cls.propshim = build/'libpropshim.so'
        cls.probe = build/'libvendorlogprobe.so'
        bionic_library(ROOT/'build/tools/propshim.c', cls.propshim, BIONIC/'libc.so')
        bionic_library(ROOT/'tests/vendor_log_probe.c', cls.probe, BIONIC/'libc.so', RT/'system/lib/liblog.so')

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def records(self, runtime_props):
        with tempfile.TemporaryDirectory(prefix='flip-log-floor-root-') as directory:
            root = Path(directory)
            for name in ('system', 'apex', 'vendor'):
                (root/name).symlink_to(RT/name)
            (root/'run').mkdir(); (root/'etc').mkdir()
            (root/'run/android-props').write_text(runtime_props)
            # The stock values that matter here: the RIL's AT channel at I, a network tag at D, one silenced.
            (root/'etc/android-props.defaults').write_text(
                'persist.log.tag.AT=I\npersist.log.tag.MTKSST=D\npersist.log.tag.Quiet=S\n')
            path = root/'logdw'
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as collector:
                collector.bind(str(path))
                collector.settimeout(10)
                result = subprocess.run(['bwrap', '--unshare-pid', '--die-with-parent', '--dev-bind', '/', '/',
                                         'qemu-arm', '-L', str(root), str(root/HOST.lstrip('/'))],
                                        env=dict(os.environ, LD_PRELOAD=f'{self.propshim}:{self.probe}',
                                                 LD_LIBRARY_PATH='/system/lib:/vendor/lib',
                                                 FLIP_TEST_SOCKETS=str(root)),
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                received = []
                while True:
                    data = collector.recv(4096)
                    tag, _, rest = data[12:].partition(b'\0')
                    text = rest.partition(b'\0')[0].decode()
                    if tag == b'Probe':
                        return received
                    received.append(text)

    def test_default_collector_level_sends_only_warnings_and_above(self):
        self.assertEqual(self.records(''), ['AT/W', 'Unlisted/W', 'Unlisted/E'])

    def test_debugging_level_reaches_the_records_again(self):
        self.assertEqual(self.records('flip.debug.log_level=3\n'),
                         ['AT/I', 'AT/W', 'MTKSST/D', 'MTKSST/I', 'Unlisted/D', 'Unlisted/I', 'Unlisted/W',
                          'Unlisted/E'])
        self.assertEqual(self.records('flip.debug.log_level=2\n')[4], 'Unlisted/V')


if __name__ == '__main__':
    unittest.main()
