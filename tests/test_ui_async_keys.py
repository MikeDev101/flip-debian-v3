"""Run real ARM/LVGL key bursts through delayed local data loads."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm') and shutil.which('arm-linux-gnueabihf-gcc'), 'ARM tools required')
class AsyncNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(['make', '-s', '-C', str(ROOT/'build/gui'), '-j4'], check=True)

    def render(self, codes, interval=0, script=None, delay=150, seconds=3):
        with tempfile.TemporaryDirectory(prefix='flip-key-burst-') as directory:
            root = Path(directory); mock = root/'mock'; mock.mkdir()
            (mock/'flip-message.draft-ui').write_text('new\t+15550100100\tDraft\t\t\t\nattachment\t/fixture/phone/Recordings/note.m4a\t\t\t\t\n')
            (mock/'flip-media.list.roots').write_text('/fixture/phone\tdirectory\t0\tPhone\t\t\n')
            folders = ('Downloads','Music','Pictures','Recordings','Videos')
            (mock/'flip-media.list.phone').write_text(''.join(f'/fixture/phone/{name}\tdirectory\t0\t{name}\t\t\n' for name in folders))
            (mock/'flip-media.list.Videos').write_text('/fixture/phone/Videos/clip.mp4\tvideo/mp4\t1024\tclip.mp4\t\t\n')
            env = dict(os.environ, FLIPUI_FAKEFB=str(root/'frame'), FLIPUI_FAKEFB1=str(root/'outer'),
                FLIPUI_MOCK=str(mock), FLIPUI_JOB_LOG=str(root/'jobs'), FLIPUI_EVENTS=str(root/'events'),
                FLIPUI_KEYSCRIPT=script or ','.join(f'{code}:{interval}' for code in codes),
                FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_MOCK_DELAY_MS=str(delay), FLIPUI_THEME='light')
            result = subprocess.run(['qemu-arm', str(ROOT/'build/gui/flip-ui')], env=env, capture_output=True, timeout=seconds+4)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            frame = (root/'frame').read_bytes()
            title = b''.join(frame[y*1024:y*1024+240*4] for y in range(18,40))
            return title, (root/'jobs').read_text()

    def test_options_wait_for_draft_attachments_before_navigation(self):
        keys = (30,28,139,108,108,108,108,28)
        fast, trace = self.render(keys)
        slow, _ = self.render(keys, interval=200)
        self.assertEqual(fast, slow)
        self.assertNotIn('flip-media list', trace)  # Attachments, not a wrapped Image row

    def test_folder_navigation_survives_two_consecutive_loads(self):
        _, trace = self.render((30,28,139,108,28,28,108,108,108,108,28))
        self.assertIn('flip-media list videos /fixture/phone/Videos 0', trace)

    def test_keys_typed_while_the_draft_loads_never_change_what_is_sent(self):
        # D21/D24: 2 and 3 typed while the composer loads its draft are taken at once (also after Down and Up), never
        # appended to the saved draft's number: the saved draft is offered instead (Open saved draft?), and Open
        # sends it whole; Cancel keeps what was typed; Send pressed during the load sends nothing.
        sends = lambda trace: [line.split(' ')[5] for line in trace.splitlines() if line.startswith('flip-message send ')]
        saves = lambda trace: [line.split(' ')[5] for line in trace.splitlines() if line.startswith('flip-message draft-save ')]
        _, trace = self.render((), script='30:1500,28:200,3:0,4:1500,139:300,28:800', delay=600, seconds=6)
        self.assertEqual(sends(trace), ['+15550100100'])
        _, trace = self.render((), script='30:1500,28:200,108:0,103:0,3:0,4:1500,139:300,28:800', delay=600, seconds=6)
        self.assertEqual(sends(trace), ['+15550100100'])
        _, trace = self.render((), script='30:1500,28:200,3:0,4:1500,48:2500', delay=600, seconds=8)
        self.assertEqual(sends(trace), [])
        self.assertEqual(set(saves(trace)), {'23'})   # Cancel keeps what was typed; never a save of the draft's number
        _, trace = self.render((), script='30:1500,28:200,28:2000', delay=600, seconds=6)
        self.assertEqual(sends(trace), [])

    def test_a_list_that_loads_shows_it_and_only_the_keys_that_act(self):
        # D24: Messages with its threads still loading after 2 s: no Open on nothing, and the shared loading dash in
        # the middle of the page; none of it once the rows are in (queue 29: New is in the row's Options).
        def run(seconds):
            with tempfile.TemporaryDirectory(prefix='flip-loading-') as directory:
                root = Path(directory); mock = root/'mock'; mock.mkdir()
                (mock/'flip-message.threads-ui').write_text('%s\tincoming\tRead\t10:24 AM\t+15550100100\tHello\n' % ('a'*64))
                env = dict(os.environ, FLIPUI_FAKEFB=str(root/'frame'), FLIPUI_FAKEFB1=str(root/'outer'), FLIPUI_MOCK=str(mock),
                    FLIPUI_EVENTS=str(root/'events'), FLIPUI_STATE_DUMP=str(root/'state'), FLIPUI_KEYSCRIPT='30:0',
                    FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_MOCK_DELAY_MS='3500', FLIPUI_THEME='light')
                result = subprocess.run(['qemu-arm', str(ROOT/'build/gui/flip-ui')], env=env, capture_output=True, timeout=seconds+4)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                last = json.loads((root/'state').read_text().splitlines()[-1])
                keys = {item['role']: item.get('text', '') for item in last['items'] if item.get('role', '').startswith('soft-')}
                frame = (root/'frame').read_bytes()
                green, blue = lambda x, y: frame[y*1024+x*4+1], lambda x, y: frame[y*1024+x*4+2]   # bytes R G B X
                dash = sum(1 for y in range(142, 190) for x in range(96, 144) if blue(x, y) > 0xd0 and green(x, y) < 0xe0)
                return (keys['soft-left'], keys['soft-middle'], keys['soft-right']), dash
        keys, dash = run(3)
        self.assertEqual(keys, ('New', '', 'Back'))
        self.assertGreater(dash, 8)
        keys, dash = run(6)
        self.assertEqual(keys, ('Options', 'Open', 'Back'))
        self.assertEqual(dash, 0)

    def test_new_opens_before_the_messages_list_finishes_loading(self):
        _, trace = self.render((), script='30:200,139:200', delay=3500)
        self.assertIn('flip-message-read threads-ui', trace)
        self.assertIn('flip-message draft-ui new', trace)

    def test_back_cancels_queued_navigation(self):
        _, trace = self.render((30,28,158))
        self.assertIn('flip-message-read threads-ui', trace)
        self.assertNotIn('flip-message draft-ui', trace)

    def test_dismissed_busy_overlay_does_not_keep_the_animation_clock_awake(self):
        with tempfile.TemporaryDirectory(prefix='flip-idle-test-') as directory:
            root = Path(directory); mock = root/'mock'; mock.mkdir()
            (mock/'flip-message.draft-ui').write_text('new\t+15550100100\tHello\t\t\t\n')
            (mock/'flip-message.send').write_text('SENT\n')
            env = dict(os.environ, FLIPUI_FAKEFB=str(root/'frame'), FLIPUI_MOCK=str(mock),
                FLIPUI_EVENTS=str(root/'events'), FLIPUI_JOB_LOG=str(root/'jobs'), FLIPUI_KEYSCRIPT='30:300,28:300,28:0',
                FLIPUI_EXIT_AFTER='4', FLIPUI_MOCK_DELAY_MS='150')
            p = subprocess.Popen(['qemu-arm',str(ROOT/'build/gui/flip-ui')], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                def voluntary():
                    text = Path(f'/proc/{p.pid}/status').read_text()
                    return int(next(x.split(':')[1] for x in text.splitlines() if x.startswith('voluntary_ctxt_switches:')))
                time.sleep(2); self.assertIsNone(p.poll())
                before = voluntary(); time.sleep(1.2)
                self.assertLess(voluntary()-before, 20)  # hidden spinner used to wake at60Hz
                p.wait(timeout=4)
                self.assertEqual(p.returncode, 0, p.stderr.read().decode())
                self.assertIn('flip-message send ', (root/'jobs').read_text())  # the overlay was really shown
            finally:
                if p.poll() is None: p.kill(); p.wait()
                p.stderr.close()

    def test_refused_or_unauthenticated_draft_promotion_keeps_typing_in_session(self):
        for mock_reply in ('#exit 4\nREFUSED\n', '', 'PROMOTED\ninvalid\n', 'PROMOTED\n1\n'):
            with tempfile.TemporaryDirectory(prefix='flip-promote-refused-') as directory:
                root = Path(directory); mock = root/'mock'; mock.mkdir()
                (mock/'flip-message.draft-ui').write_text('')
                (mock/'flip-message.draft-promote').write_text(mock_reply)
                env = dict(os.environ, FLIPUI_FAKEFB=str(root/'frame'), FLIPUI_FAKEFB1=str(root/'outer'),
                    FLIPUI_MOCK=str(mock), FLIPUI_JOB_LOG=str(root/'jobs'), FLIPUI_EVENTS=str(root/'events'),
                    FLIPUI_KEYSCRIPT='30:1000,28:200,3:0,4:2400,5:200,158:600',
                    FLIPUI_EXIT_AFTER='6', FLIPUI_MOCK_DELAY_MS='700', FLIPUI_THEME='light')
                result = subprocess.run(['qemu-arm', str(ROOT/'build/gui/flip-ui')], env=env, capture_output=True, timeout=12)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                jobs = (root/'jobs').read_text().splitlines()
                clears = [j for j in jobs if j.startswith('flip-message draft-clear ')]
                saves = [j.split(' ')[4:6] for j in jobs if j.startswith('flip-message draft-save ')]
                self.assertEqual(clears, [])
                self.assertTrue(any(k.startswith('new~') and to == '234' for k, to in saves), saves)
                self.assertFalse(any(k == 'new' for k, _ in saves), saves)
