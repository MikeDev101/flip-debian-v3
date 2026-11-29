"""Per-generation carrier/IMS restore with private files and command stubs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/'build/rootfs-overlay/usr/local/sbin/flip-radio-restore'


class RadioRestore(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='flip-radio-restore-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.bin=self.root/'bin';self.bin.mkdir()
        (self.root/'proc/123').mkdir(parents=True)
        (self.root/'proc/123/comm').write_text('flip-rild\n')
        self.status=self.root/'status';self.status.write_text('123 1 2 -1 99\n')
        self.state=self.root/'restore'
        self.log=self.root/'calls'
        helper=self.bin/'helper'
        helper.write_text('''#!/usr/bin/python3
import json,os,sys
from pathlib import Path
r=Path(os.environ['FLIP_TEST_RESTORE_ROOT']); name=Path(sys.argv[0]).name
with (r/'calls').open('a') as f:
 f.write(json.dumps(dict(command=name,args=sys.argv[1:],config_only=os.environ.get('FLIP_CARRIER_CONFIG_ONLY'),reattach=os.environ.get('FLIP_IMS_REATTACH')))+'\\n')
if name=='flip-carrier' and sys.argv[1:]==['domain']:
 if (r/'no-sim').exists(): raise SystemExit(3)
 print((r/'domain').read_text().strip() if (r/'domain').exists() else 'd1'); raise SystemExit(0)
if name=='flip-carrier' and (r/'domain-after').exists():
 after=(r/'domain-after').read_text()
 if after: (r/'domain').write_text(after)
 else: (r/'no-sim').touch()
 (r/'domain-after').unlink()
if name=='flip-carrier' and (r/'replace-owner').exists(): (r/'status').write_text('456 1 1 7 17\\n')
if name=='flip-carrier' and (r/'fail-carrier').exists(): raise SystemExit(int((r/'fail-carrier').read_text() or '1'))
if name=='flip-modem': print('OK')
''')
        helper.chmod(0o755)
        for name in ('flip-modem','flip-carrier','flip-ims'):
            (self.bin/name).symlink_to(helper)
        self.env=dict(os.environ, PATH=str(self.bin)+os.pathsep+os.environ['PATH'],
                      FLIP_TEST_RESTORE_ROOT=str(self.root),FLIP_RADIO_RESTORE_OWNER='123',
                      FLIP_RADIO_RESTORE_STATE=str(self.state),FLIP_RADIO_RESTORE_STATUS=str(self.status),
                      FLIP_RADIO_RESTORE_PROC=str(self.root/'proc'),
                      FLIP_RADIO_RESTORE_SHUTDOWN=str(self.root/'shutdown'),
                      FLIP_RADIO_RESTORE_LOCK=str(self.root/'lock'),
                      FLIP_RADIO_RESTORE_LOG=str(self.root/'restore.log'))

    def run_restore(self, *args):
        return subprocess.run([SCRIPT,*args],env=self.env,capture_output=True,timeout=9)

    def calls(self):
        """Every effect the restore had: the read-only digest query is listed by applied() separately."""
        every=[json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
        return [c for c in every if c['args']!=['domain']]

    def domain_reads(self):
        every=[json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []
        return sum(c['args']==['domain'] for c in every)

    def test_full_outer_wrapper_restores_current_sim_without_cycling_rf(self):
        self.assertEqual(self.run_restore().returncode,0)
        calls=self.calls()
        self.assertEqual(calls[0]['command'],'flip-carrier')
        self.assertEqual(calls[0]['args'],['auto'])
        self.assertEqual(calls[0]['config_only'],'1')
        self.assertEqual(calls[-1]['command'],'flip-ims')
        self.assertEqual(calls[-1]['reattach'],'0')
        commands=[c['args'][1] for c in calls if c['command']=='flip-modem']
        self.assertIn('AT+EDALLOW=1',commands)
        self.assertIn('AT+CNMI=1,2,2,1,1',commands)
        self.assertFalse(any('EFUN' in c or 'CFUN' in c for c in commands))
        self.assertEqual(self.state.read_text(),'123 ok d1\n')

    def test_handset_acceptance_reads_the_marker_this_script_writes(self):
        # tools/radio-recovery-check.py judges "restore done" from this marker on the phone. When the marker gained
        # its SIM digest the check still expected exactly "<pid> ok" and failed a good recovery.
        import re
        self.assertEqual(self.run_restore().returncode,0)
        check=(ROOT/'tools/radio-recovery-check.py').read_text()
        expression=re.search(r'restore_done=(bool\(.*?\)),\n',check).group(1)
        judge=lambda text,pid: eval(expression,{},{'restore':text.split(),'pid':pid})
        self.assertTrue(judge(self.state.read_text(),123))
        self.assertFalse(judge(self.state.read_text(),124))
        self.assertFalse(judge('123 failed d1\n',123))

    def test_changed_backend_aborts_before_programming_its_modem(self):
        (self.root/'replace-owner').touch()
        self.assertNotEqual(self.run_restore('_restore').returncode,0)
        self.assertEqual([c['command'] for c in self.calls()],['flip-carrier'])
        self.assertNotIn('ok',self.state.read_text())

    def test_concurrent_cold_boot_and_backend_hooks_share_one_completed_setup(self):
        first=subprocess.Popen([SCRIPT],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        second=subprocess.Popen([SCRIPT],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        for child in (first,second):
            out,err=child.communicate(timeout=9)
            self.assertEqual(child.returncode,0,(out,err))
        self.assertEqual(self.state.read_text(),'123 ok d1\n')
        self.assertEqual(sum(c['command']=='flip-carrier' for c in self.calls()),1)
        self.assertEqual(sum(c['command']=='flip-ims' for c in self.calls()),1)

    def test_only_a_success_for_the_current_generation_is_cached(self):
        for previous in ('456 ok d1\n','123 failed\n','123 pending\n','123 ok\n','123 ok d0\n'):
            with self.subTest(previous=previous):
                self.state.write_text(previous)
                before=len(self.calls())
                self.assertEqual(self.run_restore().returncode,0)
                self.assertGreater(len(self.calls()),before)
        self.status.write_text('456 1 1 7 17\n')
        before=len(self.calls())
        self.assertNotEqual(self.run_restore().returncode,0)
        self.assertEqual(len(self.calls()),before)

    def test_stale_owner_or_shutdown_never_sends_commands(self):
        for mode in ('owner','shutdown','wrong-comm'):
            with self.subTest(mode=mode):
                self.status.write_text('456 1 1 7 17\n' if mode=='owner' else '123 1 1 7 17\n')
                if mode=='shutdown':(self.root/'shutdown').touch()
                if mode=='wrong-comm':
                    (self.root/'shutdown').unlink(missing_ok=True)
                    (self.root/'proc/123/comm').write_text('other\n')
                self.assertNotEqual(self.run_restore('_restore').returncode,0)
                self.assertEqual(self.calls(),[])

    def test_failed_carrier_does_not_publish_success_or_enable_ims(self):
        (self.root/'fail-carrier').touch()
        self.assertEqual(self.run_restore('_restore').returncode,1)
        self.assertEqual(self.state.read_text(),'123 failed\n')
        self.assertEqual([c['command'] for c in self.calls()],['flip-carrier']*3)

    def test_invalid_owner_is_rejected_before_any_effect(self):
        self.env['FLIP_RADIO_RESTORE_OWNER']='123; bad'
        self.assertEqual(self.run_restore().returncode,2)
        self.assertEqual(self.calls(),[])

    def test_busy_setup_defers_once_and_transfers_retry_to_native_call_events(self):
        (self.root/'fail-carrier').write_text('75')
        self.assertEqual(self.run_restore().returncode,75)
        self.assertEqual(self.state.read_text(),'123 pending\n')
        self.assertEqual([c['command'] for c in self.calls()],['flip-carrier','flip-modem'])
        self.assertEqual(self.calls()[-1]['args'],['at','AT+FLIPRESTORE'])

    def test_terminal_pack_failure_is_never_blindly_retried(self):
        (self.root/'fail-carrier').write_text('78')
        self.assertEqual(self.run_restore().returncode,78)
        self.assertEqual(self.state.read_text(),'123 failed\n')
        self.assertEqual([c['command'] for c in self.calls()],['flip-carrier'])

    # Queue 54: the cache is the applied SIM and configuration, not the backend process.

    def test_same_card_again_reads_only(self):
        self.assertEqual(self.run_restore().returncode,0)
        applied=len(self.calls())
        for _ in range(3):
            self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(len(self.calls()),applied,'a repeated event wrote to the modem')
        self.assertEqual(self.state.read_text(),'123 ok d1\n')

    def test_changed_ready_card_is_configured_by_the_same_backend(self):
        self.assertEqual(self.run_restore().returncode,0)
        (self.root/'domain').write_text('d2')
        self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(sum(c['command']=='flip-carrier' for c in self.calls()),2)
        self.assertEqual(sum(c['command']=='flip-ims' for c in self.calls()),2)
        self.assertEqual(self.state.read_text(),'123 ok d2\n')
        (self.root/'domain').write_text('d1')                 # back to the first card
        self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(sum(c['command']=='flip-carrier' for c in self.calls()),3)
        self.assertEqual(self.state.read_text(),'123 ok d1\n')

    def test_not_ready_or_unreadable_card_costs_nothing(self):
        for status in ('123 0 -1 -1 99\n','123 2 -1 -1 99\n','123 -1 -1 -1 99\n'):
            with self.subTest(status=status):
                self.status.write_text(status)
                self.assertEqual(self.run_restore().returncode,0)
                self.assertEqual(self.calls(),[])
                self.assertEqual(self.domain_reads(),0,'no SIM reads without a ready card')
        self.status.write_text('123 1 2 -1 99\n')
        (self.root/'no-sim').touch()                          # READY, but its files cannot be read
        self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(self.calls(),[])
        self.assertFalse(self.state.exists())

    def test_card_changed_while_applying_is_applied_again(self):
        (self.root/'domain-after').write_text('d2')
        self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(sum(c['command']=='flip-carrier' for c in self.calls()),2)
        self.assertEqual(self.state.read_text(),'123 ok d2\n')

    def test_card_removed_while_applying_is_not_cached(self):
        (self.root/'domain-after').write_text('')
        self.assertEqual(self.run_restore().returncode,0)
        self.assertEqual(self.state.read_text(),'123 pending\n')
        (self.root/'no-sim').unlink()
        self.assertEqual(self.run_restore().returncode,0)      # the card is back: applied again
        self.assertEqual(self.state.read_text(),'123 ok d1\n')
