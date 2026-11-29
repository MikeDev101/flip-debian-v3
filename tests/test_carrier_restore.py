"""Native event-only deferred restore state machine, including callback races."""
from pathlib import Path
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]


class CarrierRestoreEvents(unittest.TestCase):
    def test_real_native_state_machine(self):
        with tempfile.TemporaryDirectory(prefix='flip-carrier-events-') as root:
            binary=Path(root)/'test'
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-pthread','-fsanitize=address,undefined',
                            '-fno-omit-frame-pointer','-fno-pie','-no-pie','-g','-o',str(binary),
                            str(ROOT/'tests/carrier_restore_host.c')],check=True)
            result=subprocess.run([binary],capture_output=True,timeout=5,check=True)
            self.assertIn(b'transitions pass',result.stdout)
