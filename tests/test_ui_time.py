"""Real ARM UI clock consumers, with private files and process-local clock fakes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm') and shutil.which('arm-linux-gnueabihf-gcc'),'ARM tools required')
# qemu runs of the ARM fixtures: their timeouts are a hang guard, not a budget (one at 20 s ran out on a host
# running the suite and 25 captures at once; alone it takes a few seconds).
class UiTime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work=tempfile.TemporaryDirectory(prefix='flip-ui-time-')
        cls.root=Path(cls.work.name)
        subprocess.run(['make','-s','-C',str(ROOT/'build/gui'),'-j4'],check=True)
        for name,excluded in (('ui_timezone_device',{'main','platform'}),('ui_job_input_device',{'main','platform'}),
                              ('ui_write_file_device',{'main','platform'}),('gui_primary_device',{'main','apps','media'}),('gui_wifi_device',{'main','apps'}),('ui_loading_device',{'main','camera'}),('ui_media_navigation_device',{'main','media'}),('ui_notifications_device',{'main','apps','message_notifications'}),('ui_call_history_seen_device',{'main','apps'})):
            subprocess.run([str(ROOT/'tools/build-ui-fixture.sh'),str(ROOT/'tests'/f'{name}.c'),
                            str(cls.root/name),*sorted(excluded)],check=True)

    @classmethod
    def tearDownClass(cls):cls.work.cleanup()

    def test_live_zone_replacement_reloads_without_restart(self):
        with tempfile.TemporaryDirectory(prefix='flip-zone-') as d:
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_TIMEZONE_DIR=d)
            r=subprocess.run(['qemu-arm',str(self.root/'ui_timezone_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_call_duration_and_end_timeout_survive_both_clock_jumps(self):
        with tempfile.TemporaryDirectory(prefix='flip-call-time-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIP_FILE_ROOT=d+'/files')
            r=subprocess.run(['qemu-arm',str(self.root/'gui_primary_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_loading_animation_is_shared_thin_and_stops_when_unused(self):
        with tempfile.TemporaryDirectory(prefix='flip-loading-ui-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIPUI_CAMERA_FRAME=d+'/camera.bgra')
            r=subprocess.run(['qemu-arm',str(self.root/'ui_loading_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_message_notification_keys_privacy_priority_and_lifetimes(self):
        with tempfile.TemporaryDirectory(prefix='flip-notification-ui-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIP_FILE_ROOT=d+'/files')
            r=subprocess.run(['qemu-arm',str(self.root/'ui_notifications_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_image_collection_navigation_and_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix='flip-media-ui-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIP_FILE_ROOT=d+'/files')
            r=subprocess.run(['qemu-arm',str(self.root/'ui_media_navigation_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_opening_call_history_clears_missed_calls(self):
        with tempfile.TemporaryDirectory(prefix='flip-calls-ui-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIP_FILE_ROOT=d+'/files',FLIPUI_JOB_LOG=d+'/jobs')
            r=subprocess.run(['qemu-arm',str(self.root/'ui_call_history_seen_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_wifi_exact_identity_saved_join_and_page_lifetimes(self):
        with tempfile.TemporaryDirectory(prefix='flip-wifi-ui-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),d],check=True,stdout=subprocess.DEVNULL)
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIPUI_FAKEFB1=d+'/outer',FLIPUI_MOCK=d+'/mock',
                FLIP_CONTACTS=d+'/contacts',FLIPUI_EVENTS=d+'/events',FLIP_FILE_ROOT=d+'/files',FLIPUI_JOB_LOG=d+'/jobs')
            r=subprocess.run(['qemu-arm',str(self.root/'gui_wifi_device')],env=env,capture_output=True,timeout=75)
            self.assertEqual(r.returncode,0,r.stderr.decode())
            trace=(Path(d)/'jobs').read_text()
            self.assertIn('flip-wifi join --hex 5361766564204e6574',trace)
            self.assertIn('flip-wifi connect --hex 5061726b2046726565 --stdin',trace)
            self.assertNotIn('synthetic-password',trace)
            self.assertNotIn('test-only-123',trace)

    def test_bounded_child_stdin_is_private_and_cancellation_safe(self):
        with tempfile.TemporaryDirectory(prefix='flip-stdin-') as d:
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIP_JOB_TEST_DIR=d)
            env.pop('FLIPUI_MOCK',None)
            r=subprocess.run(['qemu-arm',str(self.root/'ui_job_input_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())

    def test_shared_settings_writer_distinguishes_publication_boundaries(self):
        with tempfile.TemporaryDirectory(prefix='flip-settings-write-') as d:
            env=dict(os.environ,FLIPUI_FAKEFB=d+'/fb',FLIP_WRITE_TEST_DIR=d)
            r=subprocess.run(['qemu-arm',str(self.root/'ui_write_file_device')],env=env,capture_output=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stderr.decode())


if __name__=='__main__':unittest.main()
