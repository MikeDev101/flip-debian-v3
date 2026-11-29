"""Real inotify and orphan-child events drive the native IMS owner."""
from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]

class NativeImsWatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build=tempfile.TemporaryDirectory(prefix='flip-ims-build-')
        cls.binary=Path(cls.build.name)/'watch'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-o',str(cls.binary),
                        str(ROOT/'build/tools/flip-ims-watch.c')],check=True)
    @classmethod
    def tearDownClass(cls):cls.build.cleanup()
    def test_atomic_property_changes_and_child_exit_without_idle_polling(self):
        with tempfile.TemporaryDirectory(prefix='flip-ims-events-') as directory:
            root=Path(directory);state=root/'state';state.mkdir();props=root/'props';log=root/'reactions';once=root/'once';script=root/'react'
            props.write_text('persist.vendor.mtk.volte.enable=3\npersist.vendor.ims_support=1\n')
            script.write_text('#!/bin/sh\nprintf "%s\\n" "$FLIP_IMS_AUTOCFG" >> '+str(log)+'\n'
                              'if [ ! -f '+str(once)+' ]; then touch '+str(once)+'; sleep .4 & echo $! > '+str(state/'volte_ua.pid')+'; sleep .9 & fi\n')
            script.chmod(0o755)
            process=subprocess.Popen([self.binary,props,state,script],env=dict(os.environ,FLIP_IMS_READY_FALLBACK='120'))
            def count():return len(log.read_text().splitlines()) if log.exists() else 0
            def wait_rows(n):
                end=time.monotonic()+4
                while count()<n:
                    self.assertIsNone(process.poll());self.assertLess(time.monotonic(),end);time.sleep(.02)
            try:
                wait_rows(2) # startup, then adopted child exit
                self.assertEqual(log.read_text().splitlines()[-1],'1,0,0,0,1,1')
                before=count();time.sleep(.5);self.assertEqual(count(),before)
                replacement=root/'new';replacement.write_text('persist.vendor.mtk.volte.enable=0\npersist.vendor.ims_support=0\n')
                replacement.replace(props);wait_rows(before+1)
                self.assertEqual(log.read_text().splitlines()[-1],'0,0,0,0,0,0')
                before=count();time.sleep(.5);self.assertEqual(count(),before)
                # Properties a reaction does not depend on (the RIL writes the signal strength every few seconds)
                # start no helper, however the file is written; the modem's VoLTE status does, once.
                base='persist.vendor.mtk.volte.enable=0\npersist.vendor.ims_support=0\n'
                for i in range(25):
                    replacement.write_text(base+f'vendor.ril.nw.signalstrength.lte.1=-11{i%10},{i%5}\n');replacement.replace(props)
                with props.open('a') as out:out.write('vendor.ril.other=1\n')
                os.utime(props)
                time.sleep(.4);self.assertEqual(count(),before)
                replacement.write_text(base+'vendor.ril.nw.signalstrength.lte.1=-110,3\nvendor.volte_md_status=ready\n');replacement.replace(props)
                wait_rows(before+1);before=count();time.sleep(.4);self.assertEqual(count(),before)
                with props.open('a') as out:out.write('vendor.volte_md_status=reset\n')      # a later line wins
                wait_rows(before+1);before=count();time.sleep(.4);self.assertEqual(count(),before)
                with props.open('a') as out:out.write('vendor.volte_md_status=reset\n')      # the same value again: nothing
                time.sleep(.4);self.assertEqual(count(),before)
                # Other /run files must not wake this owner or fork helpers.
                for i in range(25):
                    (root/'unrelated').write_text(str(i))
                time.sleep(.2);self.assertEqual(count(),before)
                rival=subprocess.run([self.binary,props,state,script],timeout=2)
                self.assertEqual(rival.returncode,1)
                self.assertEqual((state/'supervisor.pid').read_text().strip(),str(process.pid))
            finally:
                process.terminate();process.wait(timeout=3)
