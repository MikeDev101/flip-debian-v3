"""Exercise real ARM/LVGL navigation and call keys with isolated mock actions."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm') and shutil.which('arm-linux-gnueabihf-gcc'), 'ARM tools required')
class KeypadCallNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(['make', '-s', '-C', str(ROOT / 'build/gui'), '-j4'], check=True)

    def run_ui(self, keys, event='+FLIPCALL: 4,1,1,"+15550100100"'):
        with tempfile.TemporaryDirectory(prefix='flip-ui-test-') as directory:
            root = Path(directory)
            events = root / 'events'; events.touch()
            mock = root / 'mock'; mock.mkdir()
            (mock / 'flip-call').write_text('OK\n')
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / 'fb'),
                       FLIPUI_FAKEFB1=str(root / 'outer'), FLIPUI_MOCK=str(mock),
                       FLIPUI_EVENTS=str(events), FLIPUI_JOB_LOG=str(root / 'jobs'),
                       FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER='5', FLIPUI_THEME='light')
            def incoming():
                time.sleep(1.4)
                with events.open('a') as file:
                    file.write(f'{int(time.time())} {event}\n')
            writer = threading.Thread(target=incoming); writer.start()
            result = subprocess.run(['qemu-arm', str(ROOT / 'build/gui/flip-ui')], env=env,
                                    capture_output=True, timeout=9)
            writer.join()
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            frame = (root / 'fb').read_bytes()
            # Only the title; clock and cursor blinking cannot affect it.
            title = b''.join(frame[y*1024:y*1024+240*4] for y in range(18, 40))
            return title, (root / 'jobs').read_text() if (root / 'jobs').exists() else ''

    def test_call_key_reveals_call_buried_under_messages(self):
        reference, _ = self.run_ui('')
        title, _ = self.run_ui('158:1400,30:600,231')
        self.assertEqual(title, reference)

    def test_open_answers_and_close_ends(self):
        _, jobs = self.run_ui('252=1:1500,252=0')
        self.assertIn('flip-call answer', jobs)
        self.assertNotIn('flip-call hangup', jobs)
        _, jobs = self.run_ui('158:1500,252=1:250,252=0')
        self.assertIn('flip-call hangup', jobs)
        self.assertNotIn('flip-call answer', jobs)

    def test_volume_silences_incoming_without_answering(self):
        _, jobs = self.run_ui('158:1500,114')
        self.assertIn('flip-audio-control ring-stop', jobs)          # the ring's own stop to the audio service (0cd39f0)
        self.assertNotIn('flip-call answer', jobs)
        self.assertNotIn('flip-call hangup', jobs)

    def test_incoming_call_does_not_wake_main_display_when_lid_closed(self):
        reference,_=self.run_ui('252=1',event='+FLIPCALL: idle')
        incoming,_=self.run_ui('252=1')
        self.assertEqual(incoming,reference)
