"""Real ARM/LVGL emergency-warning keys, calls and closed-lid rendering."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm'), 'ARM emulator required')
class AlertScreens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(['make','-s','-C',str(ROOT/'build/gui'),'-j4'],check=True)

    def render(self,keys='',pending=True,events=(),long_text=False,seconds=5):
        with tempfile.TemporaryDirectory(prefix='flip-alert-ui-') as temp:
            root=Path(temp)
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),str(root)],check=True)
            mock=root/'mock'
            if pending:
                shutil.copy(mock/'flip-alert.snapshot-demo',mock/'flip-alert.snapshot-ui')
            if long_text:                                  # a warning several pages long, as capture 39's
                row=(mock/'flip-alert.show-ui').read_text().rstrip('\n').split('\t')
                row[5]='TEST warning. '+''.join(f'Area {i}: avoid flooded roads and stay indoors until the warning expires. ' for i in range(1,9))+'End of test.'
                (mock/'flip-alert.snapshot-ui').write_text('1\n'+'\t'.join(row)+'\n')
            env=dict(os.environ,FLIPUI_FAKEFB=str(root/'fb'),FLIPUI_FAKEFB1=str(root/'outer'),
                FLIPUI_MOCK=str(mock),FLIP_CONTACTS=str(root/'contacts'),FLIPUI_EVENTS=str(root/'events'),
                FLIPUI_JOB_LOG=str(root/'jobs'),FLIPUI_KEYSCRIPT=keys,FLIPUI_EXIT_AFTER=str(seconds),FLIPUI_THEME='light')
            def send():
                start=time.monotonic()
                for when,event in events:
                    time.sleep(max(0,when-(time.monotonic()-start)))
                    if event=='alert':
                        shutil.copy(mock/'flip-alert.snapshot-demo',mock/'flip-alert.snapshot-ui')
                        event='+FLIPALERT: processed'
                    with (root/'events').open('a') as out:
                        out.write(f'{int(time.time())} {event}\n')
            thread=threading.Thread(target=send);thread.start()
            result=subprocess.run(['qemu-arm',str(ROOT/'build/gui/flip-ui')],env=env,
                stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=seconds+8)
            thread.join();self.assertEqual(result.returncode,0,result.stderr.decode())
            fb=(root/'fb').read_bytes()
            self.text_area=b''.join(fb[y*1024:y*1024+240*4] for y in range(40,290))      # between title and softkeys
            title=b''.join(fb[y*1024:y*1024+240*4] for y in range(18,40))
            return title,(root/'outer').read_bytes(),(root/'jobs').read_text()

    def test_a_page_that_shows_a_warning_has_the_red_title_bar_and_the_others_have_not(self):
        """Screen review B16. The bar's first row, 4 pixels in: the alert red under a warning's text (the live
        warning, and one opened from the history), the ordinary bar on the history list and after leaving."""
        red,plain=bytes((0xb4,0x23,0x18)),bytes((0x16,0x1b,0x23))
        corner=lambda title:title[4*4:4*4+3]
        live,_,_=self.render('0:1500')
        self.assertEqual(corner(live),red)
        history,_,_=self.render('28:1600,139:400,28:900')            # acknowledged; Notifications; the alert history
        self.assertEqual(corner(history),plain)
        opened,_,_=self.render('28:1600,139:400,28:400,28:900')      # ... and one alert opened from it
        self.assertEqual(corner(opened),red)
        self.assertNotEqual(live,bytes(len(live)//4*list(red+b'\xff')))        # and it is not a bare red band: the title is drawn
        left,_,_=self.render('28:1600,139:400,28:400,28:900,28:900')  # OK leaves the alert: the list under it again
        self.assertEqual(corner(left),plain)

    @staticmethod
    def ink(area):
        """Dark pixels (text) in a region read from the framebuffer (4 bytes a pixel)."""
        return sum(1 for at in range(0,len(area),4) if area[at]<128 and area[at+1]<128 and area[at+2]<128)

    def test_a_warning_longer_than_its_page_shows_a_page_of_its_text(self):
        """Found on the phone: the list was fitted to whole rows, the text is one row, and a text taller
        than the page was left out: no text at all, then one line at a time. A short warning's text for scale."""
        self.render('0:1500');short=self.ink(self.text_area)
        self.assertGreater(short,1500)
        self.render('0:1500',long_text=True);first=self.text_area
        self.assertGreater(self.ink(first),2*short)                  # a page full of text, not a strip of it
        self.render('0:1400'+',108:60'*19+',108:2000',long_text=True,seconds=7)
        self.assertGreater(self.ink(self.text_area),short)           # at its end: the last lines, more than one

    def test_quick_presses_scroll_a_long_warning_as_far_as_slow_ones_and_stop_at_its_end(self):
        """Each Down is a full step from where the scroll still running will stop: two presses 60 ms apart show
        what two presses 700 ms apart show (they used to fall short, by an amount that changed from run to run),
        and at the end of the text more presses change nothing."""
        def shown(keys,seconds=7):
            self.render(keys,long_text=True,seconds=seconds);return self.text_area
        top=shown('0:1500')
        slow=shown('0:1400,108:700,108:1800')
        quick=shown('0:1400,108:60,108:1800')
        self.assertNotEqual(slow,top)
        self.assertEqual(quick,slow)
        end=shown('0:1400'+',108:60'*13+',108:2000')
        self.assertEqual(shown('0:1400'+',108:60'*19+',108:2000'),end)
        self.assertNotEqual(end,slow)
        self.assertEqual(shown('0:1400'+',108:60'*13+',108:1200'+',103:60'*19+',103:2000',seconds=9),top)   # and back to the top

    def test_warning_uses_explicit_acknowledgement_with_no_reply_or_dial(self):
        _,_,jobs=self.render('0:1200,231:100,30:100,138:100,28')
        self.assertIn('flip-alert read '+'3'*64,jobs)
        self.assertNotIn('flip-call dial',jobs)
        self.assertNotIn('flip-message-read threads-ui',jobs)

    def test_session_exit_without_a_key_does_not_acknowledge(self):
        _,_,jobs=self.render()
        self.assertNotIn('flip-alert read ',jobs)

    def test_back_and_end_acknowledge_and_leave_the_warning(self):
        baseline,_,_=self.render(pending=False)
        for code in (158,116):
            title,_,jobs=self.render(f'0:1200,{code}')
            self.assertEqual(title,baseline)
            self.assertIn('flip-alert read '+'3'*64,jobs)

    def test_active_call_keeps_its_screen_and_alert_stays_unread(self):
        call='+FLIPCALL: 0,1,1,"+15550100100"'
        baseline,_,_=self.render(pending=False,events=((1.3,call),))
        title,_,jobs=self.render(pending=False,events=((1.3,call),(2.4,'alert')))
        self.assertEqual(title,baseline)
        self.assertNotIn('flip-alert read ',jobs)

    def test_closed_lid_alert_and_sms_keep_inner_panel_off(self):
        baseline,outer,_=self.render('252=1',pending=False)
        title,warning_outer,_=self.render('252=1',pending=False,events=((1.4,'alert'),))
        self.assertEqual(title,baseline)
        self.assertNotEqual(warning_outer,outer)
        title,_,_=self.render('252=1',pending=False,events=((1.4,'+FLIPSMS: received'),))
        self.assertEqual(title,baseline)


if __name__=='__main__':
    unittest.main()
