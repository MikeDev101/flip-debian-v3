"""Real selector + durable writer; model only the property broker and modem owner."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
NETWORK = ROOT/'build/rootfs-overlay/usr/local/sbin/flip-operator-network'
sys.path.insert(0,str(ROOT/'build/rootfs-overlay/usr/local/lib/flip'))
sys.path.insert(0,str(ROOT/'tools/platform/atomic-file'))
import carrier_pack as pack
import flip_atomic


class CarrierPackLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build=tempfile.TemporaryDirectory(prefix='flip-pack-build-')
        cls.lib=Path(cls.build.name)/'atomic.so'
        subprocess.run(['cc','-shared','-fPIC','-Wall','-Wextra','-Werror','-o',str(cls.lib),
                        str(ROOT/'tools/platform/atomic-file/flip_atomic.c')],check=True)
        cls.old_native=flip_atomic._native
        cls.old_library=os.environ.get('FLIP_ATOMIC_LIBRARY')
        os.environ['FLIP_ATOMIC_LIBRARY']=str(cls.lib);flip_atomic._native=None

    @classmethod
    def tearDownClass(cls):
        flip_atomic._native=cls.old_native
        if cls.old_library is None:os.environ.pop('FLIP_ATOMIC_LIBRARY',None)
        else:os.environ['FLIP_ATOMIC_LIBRARY']=cls.old_library
        cls.build.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='flip-pack-');self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.p=pack.Paths(**{k:root/k for k in ('pack','cxp','backup','props','state','lock','status','calls','shutdown')},
                          selector=str(ROOT/'tools/telephony/flip-carrier-pack'),data=str(ROOT/'tools/telephony/data'),
                          network=str(NETWORK))
        self.p.cxp_owner=(os.getuid(),os.getgid())    # radio:radio on the phone; this test's own ids here
        self.sysctl=root/'optr';self.sysctl.write_text('0\n')
        self.network_env=dict(os.environ,FLIP_OPERATOR_NET_SYSCTL=str(self.sysctl),FLIP_OPERATOR_NET_PROPS=str(self.p.props))
        self.p.cxp.write_bytes(b'08');self.p.cxp.chmod(0o640)
        self.p.props.write_bytes(b'')
        self.owner(123)
        self.live=8;self.events=[];self.writes=[];self.reset_result=0;self.fail_property=None
        self.coordinator=pack.Coordinator(self.p,write=self.write,run=self.run_command)

    def owner(self,pid):
        self.p.status.write_text(f'{pid} 1 1 7 20\n');self.p.calls.write_text(f'{pid}\n+FLIPCALL: idle\n')

    def config(self,operator='311480',fingerprint='a'*64):
        return dict(operator=operator,sim_fingerprint=fingerprint)

    def selected(self,operator='311480'):
        return subprocess.run([self.p.selector,'select',operator],env=dict(os.environ,FLIP_CARRIER_DATA=self.p.data),
                              capture_output=True,check=True).stdout

    def run_command(self,args,**kwargs):
        if args[0]==self.p.selector:return subprocess.run(args,**kwargs)
        if args[0]==self.p.network:return subprocess.run(args,env=self.network_env,**kwargs)
        self.events.append((args,kwargs))
        if '--property' in args:
            if args[-1]==self.fail_property:return subprocess.CompletedProcess(args,1)
            with self.p.props.open('ab') as target:target.write(args[-1].encode()+b'='+kwargs['input'])
            return subprocess.CompletedProcess(args,0)
        return subprocess.CompletedProcess(args,self.reset_result)

    def write(self,path,data,*args,**kwargs):
        self.writes.append((path,data,kwargs))
        return flip_atomic.write_bytes(path,data,*args,**kwargs)

    def at(self,command,timeout):
        self.assertEqual(command,'AT+ESBP?');self.assertEqual(timeout,5)
        return f'+ESBP: {self.live},{self.live},"94800008","02011200"\r\nOK\r\n'

    def prepare(self,config=None):
        return self.coordinator.prepare(config or self.config(),self.at)

    def ready(self,operator='311480',sbp=12):
        self.live=sbp;self.p.cxp.write_bytes(f'{sbp:02d}'.encode())
        self.p.props.write_bytes(self.selected(operator))
        self.p.pack.write_bytes(self.selected(operator))

    def test_current_pack_verifies_then_is_a_byte_for_byte_noop(self):
        self.ready();self.assertEqual(self.prepare(),12)
        self.assertEqual(self.sysctl.read_text(),'12\n')
        previous_mtime=self.sysctl.stat().st_mtime_ns
        before={p:p.read_bytes() for p in (self.p.pack,self.p.cxp,self.p.props,self.p.state)}
        self.events.clear();self.writes.clear()
        self.assertEqual(self.prepare(),12)
        self.assertEqual(self.events,[]);self.assertEqual(self.writes,[])
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(self.sysctl.stat().st_mtime_ns,previous_mtime)
        self.assertFalse(self.p.backup.exists())

    def test_change_persists_before_one_reset_and_verifies_fresh_backend(self):
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual(self.p.backup.read_bytes(),b'08')
        self.assertEqual(self.p.cxp.read_bytes(),b'12')
        self.assertEqual(self.p.cxp.stat().st_mode&0o777,0o640)
        self.assertNotIn(b'311480',self.p.pack.read_bytes())
        self.assertEqual(len(self.events),18)
        self.assertEqual(self.events[-1][0][1:],['--service','reconfigure','vendor.ril-daemon-mtk'])
        self.assertEqual(json.loads(self.p.state.read_text())['attempts'][0]['outcome'],'accepted')
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual(len(self.events),18)
        self.owner(456);self.live=12
        self.assertEqual(self.prepare(),12)
        state=json.loads(self.p.state.read_text())
        self.assertEqual(state['applied']['owner'],456);self.assertNotIn('prepared',state)
        self.assertEqual(len(state['attempts']),1)

    def test_all_shipped_pack_properties_and_open_market_fallback(self):
        # Operator map comes from this product's stock CarrierExpress, not APNs.
        for operator,sbp,op in [('310410',7,'OP07'),('310260',8,'OP08'),('311480',12,'OP12'),
                                ('310120',20,'OP20'),('311220',236,'OP236'),('20201',0,''),('99999',0,'')]:
            with self.subTest(operator=operator):
                wanted=pack._properties(self.selected(operator))
                self.assertEqual(wanted['ro.vendor.mtk_md_sbp_custom_value'],str(sbp))
                self.assertEqual(wanted['persist.vendor.operator.optr'],op)
                self.assertEqual(len(wanted),17)

    def test_unknown_carrier_clears_previous_pack_and_preserves_factory_backup(self):
        self.ready();self.prepare();self.p.backup.write_bytes(b'08')
        with self.assertRaises(pack.Pending):self.prepare(self.config('20201'))
        self.assertEqual(self.p.cxp.read_bytes(),b'00');self.assertEqual(self.p.backup.read_bytes(),b'08')
        self.assertEqual(self.sysctl.read_text(),'0\n')
        props=pack._properties(self.p.props.read_bytes())
        self.assertEqual(props['persist.vendor.operator.optr'],'');self.assertEqual(props['persist.vendor.vzw_device_type'],'0')
        self.owner(456);self.live=0
        self.assertEqual(self.prepare(self.config('20201')),0)

    def test_boot_policy_uses_the_last_exact_operator_property(self):
        prop='persist.vendor.operator.optr'
        for value,want in [('OP12',12),('OP17',12),('OP07',0),('OP20',0),('OP503',0),('OP12extra',0),('',0)]:
            with self.subTest(value=value):
                self.p.props.write_text(f'{prop}=OP12\n{prop}.other=OP12\n{prop}={value}')
                self.sysctl.write_text('7\n')
                subprocess.run([NETWORK],env=self.network_env,check=True,timeout=2)
                self.assertEqual(self.sysctl.read_text(),f'{want}\n')
        self.p.props.write_text(f'# {prop}=OP12\n{prop}.other=OP17\n')
        self.sysctl.write_text('12\n')
        subprocess.run([NETWORK],env=self.network_env,check=True,timeout=2)
        self.assertEqual(self.sysctl.read_text(),'0\n')

    def test_missing_kernel_option_is_a_noop(self):
        self.sysctl.unlink()
        subprocess.run([NETWORK,'OP12'],env=self.network_env,check=True,timeout=2)
        self.assertFalse(self.sysctl.exists())

    def test_reads_a_real_integer_sysctl_as_a_complete_value(self):
        namespace = ['unshare', '-Urn']
        if subprocess.run([*namespace,'true'],capture_output=True,timeout=2).returncode:
            self.skipTest('private network namespace unavailable')
        # This is a private, default-off per-network-namespace sysctl. Only
        # exercise the matching-value path; the helper must leave it alone.
        subprocess.run([*namespace,'sh','-ec',
            'target=/proc/sys/net/ipv4/ip_nonlocal_bind; test "$(cat "$target")" = 0; '
            'FLIP_OPERATOR_NET_SYSCTL="$target" exec "$1" OP00', 'check-optr', NETWORK],
            check=True,timeout=2)

    def test_kernel_write_refusal_does_not_strand_the_carrier_pack(self):
        self.ready()
        self.sysctl.unlink();self.sysctl.mkdir()
        output=io.StringIO()
        with contextlib.redirect_stderr(output):
            self.assertEqual(self.prepare(),12)
        self.assertEqual(output.getvalue(),'Carrier IPv6 policy unavailable\n')
        self.assertEqual(json.loads(self.p.state.read_text())['applied']['sbp'],12)

    def test_active_unknown_stale_or_shutdown_never_changes_configuration(self):
        for kind in ('active','missing','stale','shutdown'):
            with self.subTest(kind=kind):
                self.owner(123);self.p.shutdown.unlink(missing_ok=True)
                if kind=='active':self.p.calls.write_text('123\n+FLIPCALL: 0,0,1,"123"\n')
                if kind=='missing':self.p.calls.unlink()
                if kind=='stale':self.p.calls.write_text('456\n+FLIPCALL: idle\n')
                if kind=='shutdown':self.p.shutdown.touch()
                with self.assertRaises((pack.Pending,RuntimeError)):self.prepare()
                self.assertEqual(self.events,[]);self.assertEqual(self.writes,[])

    def test_only_roots_shutdown_marker_counts(self):
        """/run/flip-radio-shutdown counts only as root's regular file (flip_run.marker): a link another user
        planted there does not hold the operator pack back; root's marker still does."""
        self.owner(123);self.p.calls.write_text('123\n+FLIPCALL: idle\n')
        elsewhere=self.p.shutdown.with_name('elsewhere');elsewhere.write_text('')
        self.p.shutdown.symlink_to(elsewhere)
        try:self.prepare()
        except (pack.Pending,RuntimeError) as error:self.assertNotIn('shutdown',str(error))
        self.p.shutdown.unlink();self.p.shutdown.touch()
        with self.assertRaisesRegex(RuntimeError,'shutdown is pending'):self.prepare()

    def test_property_failure_after_last_write_still_requires_reset_on_retry(self):
        original=self.run_command
        def crash(args,**kwargs):
            result=original(args,**kwargs)
            if '--property' in args and args[-1]=='ro.vendor.mtk_md_sbp_custom_value':
                raise OSError('simulated crash after ack')
            return result
        self.live=12;self.coordinator.run=crash
        with self.assertRaises(OSError):self.prepare()
        self.assertEqual(len(pack._properties(self.p.props.read_bytes())),17)
        self.coordinator.run=original
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual(sum('--service' in a for a,k in self.events),1)

    def test_refused_busy_request_does_not_consume_reset_budget(self):
        self.reset_result=3
        with self.assertRaisesRegex(RuntimeError,'unavailable'):self.prepare()
        self.assertEqual(json.loads(self.p.state.read_text())['attempts'],[])
        self.reset_result=0
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual(len(json.loads(self.p.state.read_text())['attempts']),1)

    def test_failed_or_ambiguous_request_is_not_repeated(self):
        self.reset_result=1
        with self.assertRaises(RuntimeError):self.prepare()
        count=len(self.events)
        with self.assertRaisesRegex(RuntimeError,'investigation'):self.prepare()
        self.assertEqual(len(self.events),count)
        self.owner(456)
        with self.assertRaisesRegex(RuntimeError,'limit'):self.prepare()
        self.assertEqual(len(self.events),count)

    def test_corrupt_state_or_cxp_does_not_reset_or_rewrite(self):
        for path,data in ((self.p.state,b'{}'),(self.p.state,b'garbage'),(self.p.cxp,b'12\n')):
            with self.subTest(path=path,data=data):
                self.p.state.unlink(missing_ok=True);self.p.cxp.write_bytes(b'08');path.write_bytes(data)
                with self.assertRaises((RuntimeError,ValueError)):self.prepare()
                self.assertEqual(self.writes,[]);self.assertEqual(self.events,[])

    def test_unconfirmed_publication_never_sends_a_reset_in_that_attempt(self):
        original=self.write
        def unconfirmed(path,data,*args,**kwargs):
            original(path,data,*args,**kwargs)
            if path==self.p.cxp:raise flip_atomic.PublicationUnconfirmed(5,'injected')
        self.coordinator.write=unconfirmed
        with self.assertRaises(flip_atomic.PublicationUnconfirmed):self.prepare()
        self.assertEqual(self.events,[]);self.assertEqual(self.p.cxp.read_bytes(),b'12')
        self.assertEqual(self.p.backup.read_bytes(),b'08')

    def test_missing_selector_data_is_an_error_not_a_fallback_pack(self):
        self.p.data=str(self.p.pack.parent/'absent')
        with self.assertRaisesRegex(RuntimeError,'data'):self.prepare()
        self.assertEqual(self.writes,[]);self.assertEqual(self.events,[])

    def test_changed_backend_after_query_is_not_programmed(self):
        def at(*args,**kwargs):
            reply=self.at(*args,**kwargs);self.owner(456);return reply
        with self.assertRaisesRegex(RuntimeError,'owner changed'):self.coordinator.prepare(self.config(),at)
        self.assertEqual(self.writes,[]);self.assertEqual(self.events,[])

    def test_runtime_non_ascii_operator_name_does_not_block_ascii_pack(self):
        self.ready()
        with self.p.props.open('ab') as f:f.write('gsm.operator.alpha=רשת\n'.encode())
        self.assertEqual(self.prepare(),12)
        self.assertEqual(self.events,[])

    def test_selection_from_old_backend_cannot_configure_new_sim(self):
        with self.assertRaisesRegex(RuntimeError,'SIM selection'):
            self.coordinator.prepare(self.config(),self.at,expected_owner=456)
        self.assertEqual(self.writes,[]);self.assertEqual(self.events,[])

    def test_global_three_reset_limit_survives_new_backends_and_sim_changes(self):
        for index in range(3):
            self.owner(123+index)
            with self.assertRaises(pack.Pending):self.prepare(self.config(fingerprint=str(index)*64))
        self.owner(456)
        with self.assertRaisesRegex(RuntimeError,'limit'):self.prepare(self.config(fingerprint='f'*64))
        self.assertEqual(sum('--service' in a for a,k in self.events),3)

    def test_crash_after_reset_intent_never_repeats_unknown_request(self):
        original=self.run_command
        def crash(args,**kwargs):
            if '--service' in args:raise subprocess.TimeoutExpired(args,3)
            return original(args,**kwargs)
        self.coordinator.run=crash
        with self.assertRaises(subprocess.TimeoutExpired):self.prepare()
        self.assertEqual(json.loads(self.p.state.read_text())['attempts'][0]['outcome'],'requested')
        with self.assertRaisesRegex(RuntimeError,'investigation'):self.prepare()

    def test_published_cxp_failure_keeps_a_pending_fresh_backend_requirement(self):
        self.live=12
        original=self.run_command
        def crash(args,**kwargs):
            result=original(args,**kwargs)
            if '--property' in args and args[-1]=='persist.vendor.mtk_rtt_support':return subprocess.CompletedProcess(args,1)
            return result
        self.coordinator.run=crash
        with self.assertRaisesRegex(RuntimeError,'publication'):self.prepare()
        self.assertTrue(json.loads(self.p.state.read_text())['prepared'])
        self.assertFalse(any('--service' in a for a,k in self.events))
        self.coordinator.run=original
        with self.assertRaises(pack.Pending):self.prepare()

    # --- Issue #3: a unit whose CXP_SBP never existed (stock factory state, e.g. a 4058W or UPCI 4058G) ---
    def resets(self):
        return sum('--service' in a for a,k in self.events)

    def test_absent_cxp_matching_the_modem_default_is_never_created(self):
        self.p.cxp.unlink();self.ready();self.p.cxp.unlink()
        self.assertEqual(self.prepare(),12)
        self.assertFalse(self.p.cxp.exists());self.assertFalse(self.p.backup.exists())
        self.assertEqual(self.events,[])
        self.p.props.write_bytes(b'');self.owner(456)              # pack properties still to publish: one reset, no file
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual(self.resets(),1);self.assertFalse(self.p.cxp.exists());self.assertFalse(self.p.backup.exists())

    def test_absent_cxp_is_created_as_stock_does_and_the_reset_happens_exactly_once(self):
        self.p.cxp.unlink()                                          # live modem on 8, pack wants 12
        with self.assertRaises(pack.Pending):self.prepare()
        st=self.p.cxp.stat()
        self.assertEqual((self.p.cxp.read_bytes(),st.st_mode&0o7777,st.st_uid,st.st_gid),
                         (b'12',0o644,os.getuid(),os.getgid()))
        self.assertEqual(self.p.backup.read_bytes(),pack.FACTORY_ABSENT)
        created=[k for path,data,k in self.writes if path==self.p.cxp]
        self.assertEqual(created,[{'owner':(os.getuid(),os.getgid())}])
        self.assertEqual(self.resets(),1)
        with self.assertRaises(pack.Pending):self.prepare()          # same backend again: no second reset
        self.assertEqual(self.resets(),1)
        self.owner(456);self.live=12                                  # the reset backend boots on the new SBP
        self.assertEqual(self.prepare(),12)
        self.events.clear();self.writes.clear()
        self.assertEqual(self.prepare(),12)
        self.assertEqual((self.events,self.writes),([],[]))

    def test_absent_cxp_a_modem_that_ignores_it_is_not_reset_again(self):
        self.p.cxp.unlink()
        with self.assertRaises(pack.Pending):self.prepare()
        self.owner(456)                                               # still on 8 after the reset
        with self.assertRaisesRegex(RuntimeError,'limit'):self.prepare()
        self.assertEqual(self.resets(),1)

    def test_factory_absence_is_kept_through_later_pack_changes(self):
        self.p.cxp.unlink()
        with self.assertRaises(pack.Pending):self.prepare()
        self.owner(456);self.live=12;self.prepare()
        with self.assertRaises(pack.Pending):self.prepare(self.config('20201'))
        self.assertEqual(self.p.cxp.read_bytes(),b'00')
        self.assertEqual(self.p.backup.read_bytes(),pack.FACTORY_ABSENT)   # never our own 12 recorded as factory
        self.assertEqual([k for path,data,k in self.writes if path==self.p.cxp][-1],{'preserve':True})

    def test_absent_cxp_with_a_refused_owner_publishes_nothing_and_requests_no_reset(self):
        if not os.geteuid() or os.getuid()==1001:self.skipTest('needs an unprivileged uid other than radio')
        self.p.cxp.unlink();self.p.cxp_owner=(1001,1001)
        with self.assertRaises(PermissionError):self.prepare()
        self.assertFalse(self.p.cxp.exists());self.assertEqual(self.resets(),0)
        self.p.cxp_owner=(os.getuid(),os.getgid())                    # the retry keeps the recorded factory absence
        with self.assertRaises(pack.Pending):self.prepare()
        self.assertEqual((self.p.cxp.read_bytes(),self.p.backup.read_bytes()),(b'12',pack.FACTORY_ABSENT))

    def test_empty_or_damaged_cxp_or_backup_is_not_taken_for_absence(self):
        for cxp,backup in ((b'',None),(None,b'absen'),(None,b'absent\n'),(None,b''),(b'08',b'x8')):
            with self.subTest(cxp=cxp,backup=backup):
                self.p.state.unlink(missing_ok=True);self.p.backup.unlink(missing_ok=True);self.p.cxp.unlink(missing_ok=True)
                if cxp is not None:self.p.cxp.write_bytes(cxp)
                if backup is not None:self.p.backup.write_bytes(backup)
                self.events.clear();self.writes.clear()
                with self.assertRaises(RuntimeError):self.prepare()
                self.assertEqual(self.resets(),0)
                self.assertNotIn(self.p.cxp,[path for path,data,k in self.writes])

    def test_compact_and_extended_live_sbp_forms_are_supported_but_junk_is_not(self):
        self.ready()
        for reply in ('+ESBP: 12\nOK\n','+ESBP: 12,12,"A0","B0"\r\nOK\r\n'):
            self.assertEqual(self.coordinator.prepare(self.config(),lambda *a,**k:reply),12)
        before=len(self.writes)
        for reply in ('+ESBP: 12junk\nOK\n','+ESBP: unknown\nOK\n','ERROR\n'):
            with self.assertRaisesRegex(RuntimeError,'could not be read'):
                self.coordinator.prepare(self.config(),lambda *a,**k:reply)
        self.assertEqual(len(self.writes),before)
