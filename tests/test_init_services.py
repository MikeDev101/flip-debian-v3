"""Native init controls with private executable stubs, never stock binaries."""
import json
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / 'build/rootfs-overlay'


class NativeInitServices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-init-build-')
        cls.binary = Path(cls.build.name) / 'shim'
        # the test's user stands for root: its shutdown marker counts (flip-run-file.h)
        subprocess.run(['cc', '-Os', '-Wall', '-Wextra', '-Werror', '-DFLIP_INIT_HOST_TEST', '-DFLIP_RUN_ROOT=flip_run_env_owner()',
                        '-o', str(cls.binary), str(ROOT/'build/tools/android-shim.c')], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-init-')
        self.root = Path(self.tmp.name)
        self.sock = self.root / 'socket'
        self.props = self.root / 'props'
        self.props.touch()
        self.log = self.root / 'service-events'
        (self.root/'ccci-boot').write_text('md1:4/md2:0\n')         # the kernel's view: modem ready
        (self.root/'exit-vendor.muxreport-daemon').touch()            # the real one is a oneshot that exits
        helper = self.root / 'helper'
        # The helper stands in for every service. With FLIP_TEST_STOCK_RADIO, the radio's helper runs the tracked
        # launcher (flip-stock-radio _run -> android-as -> setpriv -> env) and stands in for the stock RIL at its end
        # (called with the RIL's "-l LIBRARY"): only the executable is replaced, by the test setpriv.
        helper.write_text('''#!/usr/bin/python3
import fcntl,json,os,re,signal,socket,sys,time
from pathlib import Path
root=Path(os.environ['FLIP_TEST_SERVICE_ROOT'])
if sys.argv[1]=='-l': name='vendor.ril-daemon-mtk'
else:
 name=sys.argv[1]
 if name=='vendor.ril-daemon-mtk' and os.environ.get('FLIP_TEST_STOCK_RADIO'):
  os.execv(os.environ['FLIP_TEST_STOCK_RADIO'],['flip-stock-radio','_run'])
def oem():
 """The descriptors bound at the OEM socket's path, as android_get_control_socket() checks it, and the environment."""
 path=str(root/'socket'/'rild-oem'); bound=[]
 for entry in os.listdir('/proc/self/fd'):
  try:
   if not os.readlink('/proc/self/fd/'+entry).startswith('socket:'): continue
   s=socket.socket(fileno=os.dup(int(entry)))
  except OSError: continue
  with s:
   if s.family==socket.AF_UNIX and s.getsockname()==path: bound.append(int(entry))
 key=os.environ.get('ANDROID_SOCKET_'+re.sub('[^A-Za-z0-9]','_','rild-oem'))   # as libcutils looks it up
 usable=key is not None and key.isdigit() and int(key) in bound
 if usable:
  with socket.socket(fileno=os.dup(int(key))) as s: s.listen(4)    # as the stock OEM client does with it
 return dict(key=key,hyphenated=os.environ.get('ANDROID_SOCKET_rild-oem'),bound=bound,usable=usable,
             cloexec=bool(fcntl.fcntl(int(key),fcntl.F_GETFD)&fcntl.FD_CLOEXEC) if usable else None)
def log(event):
 with (root/'service-events').open('a') as f: f.write(json.dumps(dict(event=event,name=name,pid=os.getpid(),restore=os.environ.get('FLIP_RADIO_RESTORE'),oem=oem() if event=='start' else None))+'\\n')
def stop(*args): log('stop'); raise SystemExit(0)
signal.signal(signal.SIGTERM,stop)
log('start')
if (root/'ignore-term').exists(): signal.signal(signal.SIGTERM,signal.SIG_IGN)
if (root/'exit-now').exists() or (root/('exit-'+name)).exists(): raise SystemExit(7)
while True: signal.pause()
''')
        helper.chmod(0o755)
        self.helper = helper
        self.serve()

    def serve(self, **extra):
        """The service manager under test (again, with EXTRA environment, after stopping the running one)."""
        if getattr(self, 'server', None):
            self.server.terminate(); self.server.wait(timeout=5)
            (self.sock/'property_service').unlink(missing_ok=True)
        self.server = subprocess.Popen([self.binary, '--init-services', self.sock, self.props],
                                       env=dict(os.environ, FLIP_TEST_SERVICE_HELPER=str(self.helper),
                                                FLIP_TEST_SERVICE_ROOT=str(self.root),
                                                FLIP_TEST_MODEM_SOCK=str(self.root/'radio'),
                                                FLIP_TEST_MODEM_BOOT=str(self.root/'ccci-boot'),
                                                FLIP_TEST_RECOVERY_WAIT_MS='700', FLIP_TEST_RECOVERY_BACKOFF_MS='250', **extra),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait(lambda: (self.sock/'property_service').exists())

    def tearDown(self):
        self.server.terminate()
        self.server.wait(timeout=5)
        self.tmp.cleanup()

    def wait(self, predicate, timeout=4):
        deadline = time.monotonic()+timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail('native service deadline')
            self.assertIsNone(self.server.poll())
            time.sleep(.01)

    def properties(self):
        return dict(line.split('=', 1) for line in self.props.read_text().splitlines() if '=' in line)

    def state(self, name):
        return self.properties().get('init.svc.'+name)

    def events(self, name=None, event=None):
        rows = [json.loads(row) for row in self.log.read_text().splitlines()] if self.log.exists() else []
        return [r for r in rows if (not name or r['name']==name) and (not event or r['event']==event)]

    def prop(self, name, value, close_early=False):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(str(self.sock/'property_service'))
            k, v = name.encode(), value.encode()
            s.sendall(struct.pack('<II',0x20001,len(k))+k+struct.pack('<I',len(v))+v)
            if close_early:
                return
            return struct.unpack('<I',s.recv(4))[0]

    def control(self, action, name):
        return self.prop('ctl.'+action,name)

    def start(self, name):
        self.assertEqual(self.control('start',name), 0)
        self.wait(lambda: bool(self.events(name,'start')))
        return self.events(name,'start')[-1]['pid']

    def test_controls_are_commands_and_start_is_idempotent(self):
        name='vendor.ccci_fsd'
        pid=self.start(name)
        self.assertEqual(self.control('start',name),0)
        self.assertEqual(self.state(name),'running')
        self.assertEqual(len(self.events(name,'start')),1)
        self.assertNotIn('ctl.start',self.properties())
        self.assertEqual(self.control('stop',name),0)
        self.wait(lambda:self.state(name)=='stopped')
        self.assertEqual(self.events(name,'stop')[0]['pid'],pid)

    def test_only_registered_services_and_actions_can_execute(self):
        for name, value in (('ctl.start','/bin/sh'), ('ctl.start','vendor.unknown'),
                            ('ctl.exec','vendor.ccci_fsd'), ('ctl.start','vendor.ccci_fsd;id')):
            self.assertNotEqual(self.prop(name,value),0)
        self.assertEqual(self.events(),[])

    def test_optional_logger_stop_is_truthful_without_starting_it(self):
        self.assertEqual(self.control('stop','emdlogger1'),0)
        self.assertEqual(self.state('emdlogger1'),'stopped')
        self.assertNotEqual(self.control('start','emdlogger1'),0)
        self.assertEqual(self.events(),[])

    def test_filesystem_helper_is_oneshot_and_restarts_on_a_new_start(self):
        (self.root/'exit-now').touch()
        self.start('vendor.ccci_fsd')
        self.wait(lambda:self.state('vendor.ccci_fsd')=='stopped')
        time.sleep(.1)
        self.assertEqual(len(self.events('vendor.ccci_fsd','start')),1)
        (self.root/'exit-now').unlink()
        self.assertEqual(self.control('start','vendor.ccci_fsd'),0)
        self.wait(lambda:len(self.events('vendor.ccci_fsd','start'))==2)

    def test_resident_stock_daemons_are_restarted_after_a_crash_like_stock_init(self):
        # the TEE registry (trustonic.rc) and the modem RF temperature bridge (init.thermal.rc): neither is a oneshot
        for name in ('mobicore','thermal'):
            with self.subTest(name=name):
                first=self.start(name)
                self.assertEqual(self.state(name),'running')
                os.kill(first,signal.SIGKILL)
                self.wait(lambda:len(self.events(name,'start'))==2,timeout=5)    # stock init restarts it (after 2 s here)
                second=self.events(name,'start')[-1]['pid']
                self.assertNotEqual(second,first)
                self.assertEqual(self.control('stop',name),0)
                self.wait(lambda:self.state(name)=='stopped')
                time.sleep(2.5)
                self.assertEqual(len(self.events(name,'start')),2)                # a planned stop is not restarted
                self.assertEqual(self.properties().get('flip.svc_crashes.'+name),'1')  # the crash counted, the stop not

    def test_only_roots_shutdown_marker_holds_the_services(self):
        """/run/flip-radio-shutdown holds every start only as root's regular file (flip-run-file.h): a link
        another user planted there does not stop the radio's restarts."""
        marker=self.root/'shutdown'; elsewhere=self.root/'elsewhere'; elsewhere.write_text('')
        marker.symlink_to(elsewhere)
        self.serve(FLIP_TEST_SHUTDOWN_MARKER=str(marker))
        self.assertEqual(self.control('start','vendor.ccci_rpcd'),0)
        marker.unlink(); marker.write_text('')
        self.assertEqual(self.control('start','vendor.ccci_fsd'),0x20)

    def test_a_planned_restart_is_not_counted_as_a_crash(self):
        name='vendor.ccci_rpcd'; self.start(name)
        self.assertEqual(self.control('restart',name),0)
        self.wait(lambda:len(self.events(name,'start'))==2)
        self.assertIsNone(self.properties().get('flip.svc_crashes.'+name))

    def test_stuck_service_stop_is_bounded_and_does_not_block_properties(self):
        (self.root/'ignore-term').touch()
        self.start('vendor.ccci_fsd')
        self.assertEqual(self.control('stop','vendor.ccci_fsd'),0)
        start=time.monotonic()
        self.assertEqual(self.prop('test.other','responsive'),0)
        self.assertLess(time.monotonic()-start,.3)
        self.wait(lambda:self.state('vendor.ccci_fsd')=='stopped',timeout=4)

    def test_explicit_restart_preserves_one_owner(self):
        name='vendor.ccci_rpcd'; first=self.start(name)
        self.assertEqual(self.control('restart',name),0)
        self.wait(lambda:len(self.events(name,'start'))==2)
        self.assertNotEqual(first,self.events(name,'start')[-1]['pid'])
        self.assertEqual(self.state(name),'running')

    RIL='vendor.ril-daemon-mtk'; MUX='vendor.muxreport-daemon'

    def crash(self):
        pid=self.events(self.RIL,'start')[-1]['pid']; os.kill(pid,signal.SIGKILL)
        self.wait(lambda:self.state(self.RIL)=='stopped')

    def modem_resets_and_comes_back(self):
        """What the stock chain does after the reset ioctl: status property, then the ready trigger."""
        (self.root/'ccci-boot').write_text('md1:1/md2:0\n')
        self.assertEqual(self.prop('vendor.ril.md_status_from_ccci','reset'),0)
        (self.root/'ccci-boot').write_text('md1:4/md2:0\n')
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)

    def quiet(self, seconds=.3):
        time.sleep(seconds); self.assertIsNone(self.server.poll())

    def idle_snapshot(self, pid):
        (self.root/'radio.calls').write_text(f'{pid}\n+FLIPCALL: idle\n')

    def test_reconfigure_requires_current_complete_idle_snapshot(self):
        pid=self.start(self.RIL)
        self.assertEqual(self.control('reconfigure',self.RIL),0x40)
        path=self.root/'radio.calls'
        for text in (f'{pid+1}\n+FLIPCALL: idle\n', f'{pid}\n+FLIPCALL: 0,0,1,"123"\n',
                     f'{pid}\n+FLIPCALL: idle\ntrailing', f'{pid}\n+FLIPCALL: idle'):
            path.write_text(text)
            self.assertEqual(self.control('reconfigure',self.RIL),0x40)
        self.idle_snapshot(pid)
        path.rename(self.root/'linked');path.symlink_to(self.root/'linked')
        self.assertEqual(self.control('reconfigure',self.RIL),0x40)
        path.unlink();os.mkfifo(path)
        self.assertEqual(self.control('reconfigure',self.RIL),0x40)
        path.unlink()
        self.assertEqual(self.control('reconfigure','vendor.ccci_fsd'),0x20)
        self.assertEqual(self.events(self.MUX,'start'),[])
        self.assertEqual(len(self.events(self.RIL,'start')),1)

    def test_reconfigure_uses_reset_then_ready_instead_of_warm_restart(self):
        pid=self.start(self.RIL);self.idle_snapshot(pid)
        self.assertEqual(subprocess.run([self.binary,'--service','reconfigure',self.RIL,
                         self.sock/'property_service'],timeout=3).returncode,0)
        self.wait(lambda:len(self.events(self.MUX,'start'))==1)
        self.assertEqual(self.control('reconfigure',self.RIL),0x40)
        self.quiet(.15)
        self.assertEqual(len(self.events(self.RIL,'start')),1)
        self.modem_resets_and_comes_back()
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.assertEqual(self.events(self.RIL,'start')[-1]['restore'],'1')
        self.assertFalse((self.root/'radio.calls').exists())
        self.assertEqual(subprocess.run([self.binary,'--service','reconfigure',self.RIL,
                         self.sock/'property_service'],timeout=3).returncode,3)

    def test_reconfigure_kills_a_stuck_backend_and_still_resets(self):
        (self.root/'ignore-term').touch()
        pid=self.start(self.RIL);self.idle_snapshot(pid)
        self.assertEqual(self.control('reconfigure',self.RIL),0)
        self.wait(lambda:len(self.events(self.MUX,'start'))==1,timeout=5)
        self.assertEqual(self.events(self.RIL,'stop'),[])
        self.assertEqual(len(self.events(self.RIL,'start')),1)
        self.modem_resets_and_comes_back()
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)

    def test_backend_crash_resets_the_modem_and_restarts_only_on_the_ready_trigger(self):
        self.start(self.RIL)
        for suffix in ('.status','.calls'):
            (self.root/('radio'+suffix)).write_text('stale')
        self.crash()
        self.assertFalse((self.root/'radio.status').exists())
        self.assertFalse((self.root/'radio.calls').exists())
        self.wait(lambda:len(self.events(self.MUX,'start'))==1)                  # stock muxreport, once
        self.assertEqual(self.properties()['vendor.ril.mux.report.case'],'2')    # the stock crash case
        self.assertEqual(self.properties()['flip.radio.recovery'],'reset')
        self.quiet()
        self.assertEqual(len(self.events(self.RIL,'start')),1)                   # not restarted onto the warm SIM
        self.assertEqual(self.control('start',self.RIL),0)                       # nor by an explicit request
        self.quiet()
        self.assertEqual(len(self.events(self.RIL,'start')),1)
        self.modem_resets_and_comes_back()
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.assertEqual(self.events(self.RIL,'start')[-1]['restore'],'1')
        self.assertEqual(self.properties()['flip.radio.recovery'],'ready')
        self.assertEqual(len(self.events(self.MUX,'start')),1)

    def test_stock_modem_init_stopping_the_dead_backend_during_recovery_does_not_strand_it(self):
        # On a reset the stock modem-init daemon sends ctl.stop for the radio daemon and CMUX, then the ready trigger.
        self.start(self.RIL); self.start('vendor.gsm0710muxd')
        self.crash(); self.wait(lambda:len(self.events(self.MUX,'start'))==1)
        self.assertEqual(self.prop('vendor.ril.md_status_from_ccci','reset'),0)
        self.assertEqual(self.control('stop',self.RIL),0)
        self.assertEqual(self.control('stop','vendor.gsm0710muxd'),0)
        self.wait(lambda:self.state('vendor.gsm0710muxd')=='stopped')
        self.quiet(.2)
        self.assertEqual(len(self.events(self.RIL,'start')),1)
        self.assertEqual(self.control('start','vendor.gsm0710muxd'),0)
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.assertEqual(self.properties()['flip.radio.recovery'],'ready')
        self.assertEqual(len(self.events(self.MUX,'start')),1)                   # CMUX stopping was planned: no second reset

    def test_a_modem_that_is_already_resetting_is_not_reset_again(self):
        self.start(self.RIL)
        self.assertEqual(self.prop('vendor.mtk.md1.status','reset'),0)           # the modem went first
        self.crash()                                                             # the backend follows it down
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='waiting')
        self.quiet()
        self.assertEqual(self.events(self.MUX,'start'),[])
        self.assertEqual(len(self.events(self.RIL,'start')),1)
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)

    def test_the_kernel_view_alone_also_prevents_a_second_reset(self):
        self.start(self.RIL)
        (self.root/'ccci-boot').write_text('md1:3/md2:0\n')                      # booting; no property seen yet
        self.crash()
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='waiting')
        self.quiet()
        self.assertEqual(self.events(self.MUX,'start'),[])
        (self.root/'ccci-boot').unlink()                                         # unreadable counts as not ready
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.crash()
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='waiting')
        self.assertEqual(self.events(self.MUX,'start'),[])

    def test_a_reset_that_never_completes_falls_back_to_a_plain_restart(self):
        self.start(self.RIL)
        self.crash()
        self.wait(lambda:len(self.events(self.MUX,'start'))==1)
        started=time.monotonic()
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='timeout')
        self.assertGreaterEqual(time.monotonic()-started,.5)                     # the bounded wait was honoured
        self.assertEqual(self.properties()['vendor.ril.muxreport.run'],'0')      # a later recovery is not refused
        self.wait(lambda:len(self.events(self.RIL,'start'))==2, timeout=6)       # plain restart, crash backoff
        self.assertEqual(len(self.events(self.MUX,'start')),1)

    def test_a_crash_loop_stops_cycling_the_modem_after_three_resets(self):
        self.start(self.RIL)
        times=[]
        for attempt in range(1,4):
            self.crash(); crashed=time.monotonic()
            self.wait(lambda:len(self.events(self.MUX,'start'))==attempt, timeout=6)
            times.append(time.monotonic()-crashed)
            self.modem_resets_and_comes_back()
            self.wait(lambda:len(self.events(self.RIL,'start'))==attempt+1)
        self.assertLess(times[0],.2)                                             # first reset at once
        self.assertGreaterEqual(times[1],.2); self.assertGreaterEqual(times[2],.45)   # then 250 ms, 500 ms backoff
        self.crash()                                                             # fourth crash in a row
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='degraded')
        self.wait(lambda:len(self.events(self.RIL,'start'))==5, timeout=6)       # plain restart instead
        self.assertEqual(len(self.events(self.MUX,'start')),3)

    def test_a_degraded_radio_is_restored_by_a_reset_once_healthy_and_idle(self):
        """After the crash-loop cap restarted the RIL alone, the alert channels and the full emergency list need a
        modem reset (found on the phone): once the RIL has been healthy, at an idle moment."""
        self.serve(FLIP_TEST_RECOVERY_HEALTHY_MS='1500', FLIP_TEST_RECOVERY_IDLE_RETRY_MS='200')
        self.start(self.RIL)
        for attempt in range(1,4):
            self.crash()
            self.wait(lambda:len(self.events(self.MUX,'start'))==attempt, timeout=6)
            self.modem_resets_and_comes_back()
            self.wait(lambda:len(self.events(self.RIL,'start'))==attempt+1)
        self.crash()
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='degraded')
        self.wait(lambda:len(self.events(self.RIL,'start'))==5, timeout=6)    # the RIL alone
        pid=self.events(self.RIL,'start')[-1]['pid']
        self.quiet(2.0)                                                          # healthy now, but not idle: no reset
        self.assertEqual(len(self.events(self.MUX,'start')),3)
        self.idle_snapshot(pid)
        self.wait(lambda:len(self.events(self.MUX,'start'))==4)                 # the stock reset path
        self.assertEqual(self.properties().get('flip.radio.recovery'),'reset')
        self.modem_resets_and_comes_back()
        self.wait(lambda:len(self.events(self.RIL,'start'))==6)
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='ready')
        self.quiet(2.0)                                                          # and only once
        self.assertEqual(len(self.events(self.MUX,'start')),4)

    def test_planned_stop_restart_and_shutdown_never_reset_the_modem(self):
        self.start(self.RIL)
        self.assertEqual(self.control('restart',self.RIL),0)
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.assertEqual(self.control('stop',self.RIL),0)
        self.wait(lambda:self.state(self.RIL)=='stopped')
        self.quiet()
        self.assertEqual(self.events(self.MUX,'start'),[])
        self.assertNotIn('flip.radio.recovery',self.properties())
        self.start(self.RIL)
        self.server.terminate(); self.server.wait(timeout=5)                     # phone shutdown
        self.assertEqual(self.events(self.MUX,'start'),[])
        self.assertNotIn('vendor.ril.mux.report.case',self.properties())
        self.server=subprocess.Popen(['true'])                                   # for tearDown

    def test_shutdown_during_a_pending_reset_cancels_it(self):
        self.start(self.RIL)
        self.crash(); self.wait(lambda:len(self.events(self.MUX,'start'))==1)
        self.modem_resets_and_comes_back(); self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.crash()                                                             # second reset is in its backoff
        self.wait(lambda:self.properties().get('flip.radio.recovery')=='backoff')
        (self.root/'ignore-term').touch(); self.start('vendor.ccci_fsd')         # shutdown outlasts the backoff
        self.server.terminate(); self.server.wait(timeout=8)
        self.assertEqual(len(self.events(self.MUX,'start')),1)
        self.assertEqual(self.properties()['flip.radio.recovery'],'backoff')     # the pending reset was dropped
        self.server=subprocess.Popen(['true'])

    def test_modem_reset_property_invalidates_stale_lte_immediately(self):
        for suffix in ('.status','.calls'):
            (self.root/('radio'+suffix)).write_text('stale')
        self.assertEqual(self.prop('vendor.ril.md_status_from_ccci','reset'),0)
        self.assertFalse((self.root/'radio.status').exists())
        self.assertFalse((self.root/'radio.calls').exists())

    def test_muxreport_property_starts_only_one_stock_oneshot(self):
        self.assertEqual(self.prop('vendor.ril.muxreport','1'),0)
        self.wait(lambda:bool(self.events('vendor.muxreport-daemon','start')))
        self.assertEqual(self.prop('vendor.ril.muxreport','1'),0)
        self.assertEqual(len(self.events('vendor.muxreport-daemon','start')),1)

    def test_stock_ready_trigger_preserves_initial_bootstrap_and_restarts_after_reset(self):
        name='vendor.ril-daemon-mtk'
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)
        self.assertEqual(self.events(name,'start'),[])
        self.start(name)
        self.assertIsNone(self.events(name,'start')[-1]['restore'])
        self.assertEqual(self.control('stop',name),0)
        self.wait(lambda:self.state(name)=='stopped')
        self.assertEqual(self.prop('vendor.ril.mtk','1'),0)
        self.wait(lambda:len(self.events(name,'start'))==2)
        self.assertEqual(self.state(name),'running')
        self.assertEqual(self.events(name,'start')[-1]['restore'],'1')

    def test_a_disconnected_property_client_cannot_kill_the_daemon(self):
        self.prop('test.closed','value',close_early=True)
        self.assertEqual(self.prop('test.alive','yes'),0)
        self.assertIsNone(self.server.poll())

    def test_native_control_client_matches_the_android_protocol(self):
        result=subprocess.run([self.binary,'--service','start','vendor.ccci_rpcd',
                               self.sock/'property_service'],timeout=3)
        self.assertEqual(result.returncode,0)
        self.wait(lambda:bool(self.events('vendor.ccci_rpcd','start')))
        self.assertNotEqual(subprocess.run([self.binary,'--service','start','unknown',
                                           self.sock/'property_service'],timeout=3).returncode,0)

    # The RIL's OEM socket (stock mtkrild.rc "socket rild-oem stream 660 radio system"), which the stock modem
    # thermal bridge connects to (docs/platform/thermal-charging.md, "Modem RF temperature").
    NO_OEM = dict(key=None, hyphenated=None, bound=[], usable=False, cloexec=None)

    def node(self):
        return self.sock/'rild-oem'

    def oem(self, name=None):
        return self.events(name or self.RIL,'start')[-1]['oem']

    def chain(self, **extra):
        """Serve again, the radio started through the tracked launchers: flip-stock-radio _run, android-as (both as
        tracked), a recording setpriv that drops nothing and puts the helper where the stock RIL executable is, then env."""
        setpriv=self.root/'setpriv'
        setpriv.write_text('''#!/usr/bin/python3
import json,os,sys
args=sys.argv[1:]; options=[]
while args and args[0].startswith('--'): options.append(args.pop(0))
with open(os.path.join(os.environ['FLIP_TEST_SERVICE_ROOT'],'setpriv-calls'),'a') as f: f.write(json.dumps(options)+'\\n')
os.execvp(args[0],[os.environ['FLIP_TEST_SERVICE_HELPER'] if a=='/vendor/bin/hw/mtkfusionrild' else a for a in args])
''')
        setpriv.chmod(0o755)
        (self.root/'bin').mkdir(exist_ok=True)
        (self.root/'bin/android-as').symlink_to(OVERLAY/'usr/local/bin/android-as')
        # stock's group (system) is not the owner's own: a group of this user other than its own, where it has one
        self.socket_gid=next((g for g in os.getgroups() if g!=os.getegid()),os.getegid())
        self.serve(FLIP_TEST_SOCKET_GID=str(self.socket_gid), FLIP_TEST_STOCK_RADIO=str(OVERLAY/'usr/local/sbin/flip-stock-radio'), FLIP_SETPRIV=str(setpriv),
                   FLIP_STOCK_IDENTITIES=str(OVERLAY/'usr/share/flip/stock-identities'),
                   FLIP_OUR_IDENTITIES=str(OVERLAY/'usr/share/flip/our-identities'),
                   FLIP_EXTRA_GROUPS=str(OVERLAY/'usr/share/flip/extra-groups'),
                   PATH='%s:/usr/bin:/bin' % (self.root/'bin'), **extra)

    def holders(self):
        """The processes (the service manager and every helper started) holding a socket bound at the OEM path."""
        inodes={line.split()[6] for line in Path('/proc/net/unix').read_text().splitlines()[1:]
                if len(line.split())>=8 and line.split()[7]==str(self.node())}
        found=set()
        for pid in {self.server.pid,*(e['pid'] for e in self.events())}:
            try: links={os.readlink('/proc/%d/fd/%s' % (pid,fd)) for fd in os.listdir('/proc/%d/fd' % pid)}
            except OSError: continue
            if any('socket:[%s]' % inode in links for inode in inodes): found.add(pid)
        return found

    def connects(self):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2); client.connect(str(self.node()))
        return True

    def test_the_oem_socket_reaches_the_stock_ril_through_the_tracked_launchers(self):
        self.chain()
        pid=self.start(self.RIL)
        oem=self.oem()
        info=self.node().lstat()
        self.assertTrue(stat.S_ISSOCK(info.st_mode))
        self.assertEqual((stat.S_IMODE(info.st_mode),info.st_uid,info.st_gid),(0o660,os.getuid(),self.socket_gid))
        self.assertTrue(oem['usable'],oem)                       # ANDROID_SOCKET_rild-oem names the bound socket it holds
        self.assertEqual(oem['bound'],[int(oem['key'])])         # one descriptor of it, the one named
        self.assertFalse(oem['cloexec'])                         # as stock init passes it
        self.assertIsNone(oem['hyphenated'])                     # a name libcutils never reads
        self.assertEqual(len((self.root/'setpriv-calls').read_text().splitlines()),1)   # through android-as's setpriv
        options=json.loads((self.root/'setpriv-calls').read_text())
        self.assertIn('--reuid=1001',options)                    # stock's radio, and flip-run to create its files in /run
        self.assertEqual([o for o in options if o.startswith('--groups=')][0].split(',')[-1],'2900')
        self.assertEqual(self.properties()['flip.socket.rild-oem'],'passed')
        self.assertTrue(self.connects())                         # the name reaches the RIL's listener
        self.assertEqual(self.holders(),{pid})                   # the service manager keeps no copy
        self.start('vendor.ccci_fsd')
        self.assertEqual(self.oem('vendor.ccci_fsd'),self.NO_OEM)   # no other service gets it, nor its number

    def test_the_service_manager_hands_the_socket_on_by_stock_inits_published_name(self):
        self.start(self.RIL)                                     # the helper started directly: no launcher, no env
        oem=self.oem()
        self.assertEqual(oem['bound'],[int(oem['key'])])
        self.assertGreaterEqual(int(oem['key']),3)

    def test_each_radio_generation_gets_a_fresh_socket_and_its_name_goes_with_it(self):
        self.chain()
        self.start(self.RIL); first=self.node().lstat().st_ino
        self.crash()
        self.assertFalse(self.node().exists())                   # as stock init: the name goes when the service exits
        self.modem_resets_and_comes_back()
        self.wait(lambda:len(self.events(self.RIL,'start'))==2)
        self.assertTrue(self.oem()['usable']); self.assertNotEqual(self.node().lstat().st_ino,first)
        self.assertTrue(self.connects())
        self.assertEqual(self.control('restart',self.RIL),0)    # a planned restart too
        self.wait(lambda:len(self.events(self.RIL,'start'))==3)
        self.assertTrue(self.oem()['usable']); self.assertTrue(self.connects())
        self.assertEqual(self.control('stop',self.RIL),0); self.wait(lambda:self.state(self.RIL)=='stopped')
        self.assertFalse(self.node().exists())
        self.assertEqual(self.holders(),set())

    def test_an_existing_entry_is_never_replaced_and_the_radio_still_starts(self):
        self.chain()                                             # through the real launchers: started without it
        node=self.node()
        def foreign(listening):
            held=socket.socket(socket.AF_UNIX); held.bind(str(node))
            if listening: held.listen(1)
            self.addCleanup(held.close)
            return held
        makers={'regular file':lambda:node.write_text('foreign\n'), 'symlink':lambda:node.symlink_to(self.root/'none'),
                'directory':lambda:node.mkdir(), 'bound socket':lambda:foreign(False),
                'listening socket':lambda:foreign(True)}
        for kind,make in makers.items():
            with self.subTest(kind=kind):
                held=make(); before=node.lstat()
                starts=len(self.events(self.RIL,'start'))
                self.assertEqual(self.control('start',self.RIL),0)
                self.wait(lambda:len(self.events(self.RIL,'start'))==starts+1)
                self.assertEqual(self.oem(),self.NO_OEM)
                self.assertEqual(self.properties()['flip.socket.rild-oem'],'refused-occupied')
                self.assertEqual(self.control('stop',self.RIL),0); self.wait(lambda:self.state(self.RIL)=='stopped')
                after=node.lstat()                                # untouched, also by the radio's exit
                self.assertEqual((after.st_ino,after.st_mode,after.st_mtime_ns),(before.st_ino,before.st_mode,before.st_mtime_ns))
                if isinstance(held,socket.socket):
                    self.assertEqual(held.getsockname(),str(node)); held.close()
                node.rmdir() if kind=='directory' else node.unlink()

    def test_a_name_replaced_while_the_radio_runs_is_left_alone(self):
        self.start(self.RIL)
        self.node().unlink()                                     # someone else's socket in its place
        foreign=socket.socket(socket.AF_UNIX); foreign.bind(str(self.node())); self.addCleanup(foreign.close)
        before=self.node().lstat()
        self.crash()                                             # its exit removes only the node it bound
        self.assertEqual(self.node().lstat().st_ino,before.st_ino)
        self.assertEqual(foreign.getsockname(),str(self.node()))

    def test_a_directory_others_may_write_is_refused(self):
        self.sock.chmod(0o775)
        self.start(self.RIL)
        self.assertEqual(self.properties()['flip.socket.rild-oem'],'refused-directory')
        self.assertFalse(self.node().exists()); self.assertEqual(self.oem(),self.NO_OEM)

    @unittest.skipIf(os.geteuid()==0,'root can give the socket to any owner')
    def test_a_socket_that_cannot_be_owned_as_stock_is_removed_and_refused(self):
        self.serve(FLIP_TEST_SOCKET_UID='0')                     # stock's owner, which this user cannot give
        self.start(self.RIL)
        self.assertEqual(self.properties()['flip.socket.rild-oem'],'refused-owner')
        self.assertFalse(self.node().exists()); self.assertEqual(self.oem(),self.NO_OEM)

    def test_shutdown_removes_the_name_with_the_radio(self):
        self.start(self.RIL); self.assertTrue(self.node().exists())
        self.server.terminate(); self.server.wait(timeout=5)
        self.assertFalse(self.node().exists())
        self.server=subprocess.Popen(['true'])                   # for tearDown

    def test_the_modem_thermal_bridge_runs_as_stock_system_without_the_socket(self):
        name='thermal'
        self.start(name)
        self.assertEqual(self.oem(name),self.NO_OEM)
        # its command line in the service table, through the real android-as: stock's system:system, no capabilities
        source=(ROOT/'build/tools/android-init-services.h').read_text()
        entry=source[source.index('{.name="thermal"'):]
        argv=[a for a in entry[entry.index('.argv={')+7:entry.index('NULL}')].replace('"','').split(',') if a]
        self.assertEqual(argv,['/usr/local/bin/android-as','thermal','/usr/local/bin/android-run','--logged',
                               '/vendor/bin/thermal'])
        done=subprocess.run(['sh',str(OVERLAY/'usr/local/bin/android-as'),*argv[1:]],capture_output=True,text=True,
                            env=dict(PATH='/usr/bin:/bin',FLIP_SETPRIV='echo',
                                     FLIP_STOCK_IDENTITIES=str(OVERLAY/'usr/share/flip/stock-identities'),
                                     FLIP_OUR_IDENTITIES=str(OVERLAY/'usr/share/flip/our-identities')),timeout=5)
        self.assertEqual(done.stdout.split(),['--reuid=1000','--regid=1000','--clear-groups','--inh-caps=-all',
                                              '--ambient-caps=-all','--bounding-set=-all',*argv[2:]])
