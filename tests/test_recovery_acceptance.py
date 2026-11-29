"""A radio recovery must restore framework readiness as well as registration."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('recovery',Path(__file__).resolve().parents[1]/'tools/radio-recovery-check.py')
recovery=importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class RecoveryAcceptance(unittest.TestCase):
    def setUp(self):
        self.ready=dict(registered=True,ims=True,sms_ready=True,alerts_ready=True,ecc_count=6)

    def test_registration_alone_cannot_pass_a_warm_backend(self):
        for key in ('registered','ims','sms_ready','alerts_ready'):
            with self.subTest(key=key):
                state={**self.ready,key:False}
                self.assertIn(key,recovery.readiness_errors(state,self.ready))
        self.assertTrue(recovery.readiness_errors({**self.ready,'ecc_count':4},self.ready))

    def test_expected_list_comes_from_the_same_sim_baseline(self):
        self.assertFalse(recovery.readiness_errors(self.ready,self.ready))
        other={**self.ready,'ecc_count':2}
        self.assertFalse(recovery.readiness_errors(other))
        self.assertFalse(recovery.readiness_errors(other,other))
        self.assertTrue(recovery.readiness_errors({**other,'ecc_count':0},other))



class HangAndAssert(unittest.TestCase):
    """The hang class judges what stock guarantees for a hung RIL; the fault scripts stop and continue in one process."""

    def rows(self, **late):
        return [dict(at=0.0,gui=True,locks=[]),dict(at=30.0,gui=True,locks=['radio-req']),
                dict(at=66.0,gui=True,locks=[]),dict(at=85.0,**{'gui':True,'locks':[],**late})]

    def test_a_short_lock_and_a_live_gui_pass(self):
        self.assertEqual(recovery.hang_errors(self.rows()),[])

    def test_a_lock_held_past_sixty_seconds_fails(self):
        self.assertEqual(recovery.hang_errors(self.rows(locks=['radio-req'])),
                         ['Wake lock held past 60 s of a hung RIL: radio-req'])

    def test_a_lock_already_held_before_the_hang_is_not_the_rils(self):
        rows=self.rows(locks=['flip-ui'])
        self.assertEqual(recovery.hang_errors(rows,baseline=['flip-ui']),[])
        self.assertTrue(recovery.hang_errors(rows+[dict(at=88.0,gui=True,locks=['flip-ui','radio-req'])],
                                             baseline=['flip-ui']))

    def test_a_lost_gui_or_phone_fails(self):
        self.assertIn('GUI gone while the RIL was stopped',recovery.hang_errors(self.rows(gui=False)))
        self.assertIn('Phone unreachable while the RIL was stopped',
                      recovery.hang_errors(self.rows()+[dict(at=88.0,unreachable=True)]))

    def scripts(self, kind, hold=0):
        sent=[]
        class Done: returncode=0
        original=recovery.remote
        recovery.remote=lambda script,timeout=6:(sent.append(script),Done)[1]
        try:
            self.assertTrue(recovery.fault(kind,dict(radio=4242,mux=77),hold))
        finally:
            recovery.remote=original
        return sent[0]

    def test_hang_stops_and_continues_in_one_detached_phone_process(self):
        script=self.scripts('hang',90)
        self.assertIn("kill -STOP 4242; sleep 90; kill -CONT 4242",script)
        self.assertIn("setsid",script)
        self.assertIn("comm').read_text().strip()=='flip-rild'",script)
        self.assertIn("+FLIPCALL: idle",script)                       # never during a call
        compile(script,'hang','exec')

    def test_assert_uses_the_stock_forced_assert(self):
        script=self.scripts('assert')
        self.assertIn("['/usr/local/sbin/ccci-reset','assert']",script)
        compile(script,'assert','exec')

    def test_a_snapshot_only_reads(self):
        # Other tools take snapshots (call_faults, check-ui-navigation); a snapshot that set the quiet test mode left
        # the loudspeaker refused for whatever ran next. The run's own state is set and undone by main.
        self.assertNotIn('flip-quiet-test', recovery.REMOTE)
        self.assertNotIn('wake_lock', recovery.REMOTE.replace("read('/sys/power/wake_lock')", ''))
        import inspect
        main = inspect.getsource(recovery.main)
        self.assertLess(main.index('prepare()'), main.index('snapshot()'))
        self.assertIn('flip-quiet-test', inspect.getsource(recovery.cleanup))
        self.assertIn('wake_unlock', inspect.getsource(recovery.cleanup))

    def test_the_phone_side_scripts_parse(self):
        compile(recovery.REMOTE,'remote','exec')
        compile(recovery.HELD,'held','exec')
        self.assertIn('radio_state=',recovery.REMOTE)


if __name__=='__main__':unittest.main()
