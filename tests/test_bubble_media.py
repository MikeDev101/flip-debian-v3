"""A conversation's picture messages on the real ARM GUI (tests/ui_bubble_media_device.c): several photos, a video's
poster, a missing picture, OK on each, and a long thread's bounded pictures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm') and shutil.which('arm-linux-gnueabihf-gcc'), 'ARM tools required')
class BubbleMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(prefix='flip-bubble-media-')
        cls.binary = Path(cls.work.name) / 'ui_bubble_media_device'
        subprocess.run([str(ROOT / 'tools/build-ui-fixture.sh'), str(ROOT / 'tests/ui_bubble_media_device.c'),
                        str(cls.binary), 'inline_media'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def test_picture_messages_in_a_conversation(self):
        with tempfile.TemporaryDirectory(prefix='flip-bubble-media-run-') as d:
            subprocess.run(['python3', str(ROOT / 'tools/ui-preview-fixtures.py'), d], check=True, stdout=subprocess.DEVNULL)
            env = dict(os.environ, FLIPUI_FAKEFB=d + '/fb', FLIPUI_FAKEFB1=d + '/outer', FLIPUI_MOCK=d + '/mock',
                       FLIP_CONTACTS=d + '/contacts', FLIPUI_EVENTS=d + '/events', FLIP_FILE_ROOT=d + '/files',
                       FLIP_MEDIA_CACHE=d + '/cache', FLIPUI_GALLERY_TOKEN='9' * 32)
            env.pop('FLIP_BUBBLE_PREVIEW', None)
            # a hang guard, not a budget (qemu under a loaded host)
            r = subprocess.run(['qemu-arm', str(self.binary)], env=env, capture_output=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr.decode() + r.stdout.decode())
            self.assertIn(b'bounded long thread: OK', r.stdout)


if __name__ == '__main__':
    unittest.main()
