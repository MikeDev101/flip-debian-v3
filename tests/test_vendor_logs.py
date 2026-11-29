"""Real bounded logging sockets, rotation, exec ownership and backpressure."""
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
LIMIT=32768


class VendorLogs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build=tempfile.TemporaryDirectory(prefix='flip-log-build-')
        cls.binary=Path(cls.build.name)/'shim'
        subprocess.run(['cc','-Os','-Wall','-Wextra','-Werror',f'-DFLIP_VENDOR_LOG_LIMIT={LIMIT}',
                        '-o',str(cls.binary),str(ROOT/'build/tools/android-shim.c')],check=True)
        writer=Path(cls.build.name)/'writer.c'
        writer.write_text('#include <unistd.h>\nint main(void){char b; ssize_t n=write(1,"ready\\n",6);'
                          '(void)n; if(read(0,&b,1)!=1)return 2; n=write(1,"after\\n",6);'
                          '(void)n; return 7;}\n')
        cls.writer=Path(cls.build.name)/'writer'
        subprocess.run(['cc','-Wall','-Wextra','-Werror','-o',str(cls.writer),str(writer)],check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='flip-logs-')
        self.root=Path(self.tmp.name)
        self.sockets=self.root/'sockets';self.props=self.root/'props';self.props.touch()
        self.log=self.root/'vendor.log';self.previous=self.root/'vendor.log.1'
        self.server=None

    def tearDown(self):
        if self.server and self.server.poll() is None:
            self.server.terminate();self.server.wait(timeout=3)
        self.tmp.cleanup()

    def wait(self,predicate,timeout=3):
        deadline=time.monotonic()+timeout
        while not predicate():
            self.assertIsNone(self.server.poll())
            if time.monotonic()>=deadline:self.fail('log deadline')
            time.sleep(.01)

    def start(self):
        self.server=subprocess.Popen([self.binary,'--log-file',self.log,self.sockets,self.props],
                                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.wait(lambda:(self.sockets/'vendor_stdio').exists())

    def packet(self,message,priority=6):
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as s:
            s.settimeout(2)
            s.sendto(struct.pack('<BHII',0,1,0,0)+bytes([priority])+b'Test\0'+message.encode()+b'\0',
                     str(self.sockets/'logdw'))

    def text(self):
        try:
            return self.log.read_text(errors='replace')
        except FileNotFoundError:       # rotation can replace the pathname between lookups
            return ''

    def prop(self,name,value):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3);s.connect(str(self.sockets/'property_service'))
            k,v=name.encode(),value.encode()
            s.sendall(struct.pack('<II',0x20001,len(k))+k+struct.pack('<I',len(v))+v)
            return struct.unpack('<I',s.recv(4))[0]

    def log_level(self,level):
        return subprocess.run([self.binary,'--log-level',str(level),self.sockets/'property_service'],
                              capture_output=True,timeout=3)

    def test_normal_mode_keeps_warnings_errors_and_drops_debug_info(self):
        self.start()
        for priority,word in ((2,'verbose'),(3,'debug'),(4,'info'),(5,'warning'),(6,'error')):
            self.packet(word,priority)
        self.wait(lambda:'error' in self.text())
        text=self.text()
        self.assertIn('log W/Test: warning',text);self.assertIn('log E/Test: error',text)
        for word in ('verbose','debug','info'):self.assertNotIn(word,text)

    def test_competing_server_cannot_unlink_live_sockets(self):
        self.start()
        rival=subprocess.run([self.binary,'--log-file',self.log,self.sockets,self.root/'other-props'],
                             capture_output=True,timeout=1)
        self.assertEqual(rival.returncode,1)
        self.packet('still-owned');self.wait(lambda:'still-owned' in self.text())
        self.assertEqual(self.prop('test.alive','yes'),0)

    def test_debug_can_be_enabled_and_disabled_without_restarting_services(self):
        self.start();pid=self.server.pid
        self.assertEqual(self.log_level(2).returncode,0)
        self.packet('diagnostic-marker',3);self.wait(lambda:'diagnostic-marker' in self.text())
        self.assertEqual(self.log_level(5).returncode,0)
        self.packet('hidden-marker',3);self.packet('finished-marker',6)
        self.wait(lambda:'finished-marker' in self.text())
        self.assertNotIn('hidden-marker',self.text());self.assertEqual(self.server.pid,pid)
        self.assertNotEqual(self.log_level(8).returncode,0)
        self.assertNotEqual(self.prop('flip.debug.log_level','2x'),0)

    def test_rotation_bounds_both_files_and_keeps_recent_faults(self):
        self.start()
        for n in range(18):self.packet(f'row{n}:'+('x'*1900),5)
        self.packet('recent-fault',6);self.packet('finish-marker',6)
        self.wait(lambda:'finish-marker' in self.text())
        self.assertTrue(self.previous.exists())
        for path in (self.log,self.previous):
            self.assertLessEqual(path.stat().st_size,LIMIT)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
        self.assertIn('recent-fault',self.text()+self.previous.read_text())

    def test_old_oversized_public_logs_are_migrated_and_private(self):
        self.log.write_text('x'*(LIMIT+1));self.log.chmod(0o644)
        self.previous.write_text('x'*(LIMIT+1));self.previous.chmod(0o644)
        self.start();self.packet('new-marker');self.wait(lambda:'new-marker' in self.text())
        for path in (self.log,self.previous):
            self.assertLessEqual(path.stat().st_size,LIMIT)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)

    def test_sink_symlink_is_not_followed_and_property_service_survives(self):
        target=self.root/'unrelated';target.write_text('untouched')
        self.log.symlink_to(target)
        self.start();self.packet('dropped');self.assertEqual(self.prop('test.alive','yes'),0)
        self.assertEqual(target.read_text(),'untouched')

    def test_failed_rotation_never_grows_past_the_limit_or_stalls_control(self):
        self.start();self.previous.mkdir()
        for n in range(30):self.packet('x'*1900)
        self.assertEqual(self.prop('test.alive','yes'),0)
        self.assertLessEqual(self.log.stat().st_size,LIMIT)

    def test_logged_exec_preserves_pid_and_exit_status(self):
        self.start()
        with subprocess.Popen([self.binary,'--log-exec',self.writer],stdin=subprocess.PIPE,
                              env=dict(os.environ,FLIP_LOG_SOCKET=str(self.sockets/'vendor_stdio'))) as child:
            self.wait(lambda:'ready' in self.text())
            self.assertIn(f'stdio[{child.pid}]',self.text())
            child.stdin.write(b'x');child.stdin.flush()
            self.assertEqual(child.wait(timeout=2),7)
        self.wait(lambda:'after' in self.text())

    def test_logger_failure_does_not_sigpipe_a_helper(self):
        self.start()
        with subprocess.Popen([self.binary,'--log-exec',self.writer],stdin=subprocess.PIPE,
                              env=dict(os.environ,FLIP_LOG_SOCKET=str(self.sockets/'vendor_stdio'))) as child:
            self.wait(lambda:'ready' in self.text())
            self.server.terminate();self.server.wait(timeout=2)
            child.stdin.write(b'x');child.stdin.flush()
            self.assertEqual(child.wait(timeout=2),7)

    def test_missing_logger_does_not_prevent_execution(self):
        result=subprocess.run([self.binary,'--log-exec','/bin/sh','-c','printf discarded; exit 7'],
                              env=dict(os.environ,FLIP_LOG_SOCKET=str(self.root/'absent')),
                              capture_output=True,timeout=1)
        self.assertEqual(result.returncode,7);self.assertEqual(result.stdout,b'')

    def test_stream_flood_does_not_starve_property_requests(self):
        self.start()
        stop=threading.Event();sent=threading.Event()
        def flood():
            with socket.socket(socket.AF_UNIX) as stream:
                stream.connect(str(self.sockets/'vendor_stdio'));stream.settimeout(.05)
                while not stop.is_set():
                    try:
                        stream.sendall(b'x'*4096);sent.set()
                    except socket.timeout:pass
        worker=threading.Thread(target=flood);worker.start()
        try:
            self.assertTrue(sent.wait(2), "flood producer did not start")
            start=time.monotonic()
            for n in range(10):self.assertEqual(self.prop('test.counter',str(n)),0)
            self.assertLess(time.monotonic()-start,1)
        finally:
            stop.set();worker.join(timeout=1)
        # The reader can still rotate after the client has closed. Capture an
        # open inode, rather than racing exists() -> rename() -> stat(path).
        sizes=[]
        def snapshot():
            try:
                with self.log.open('rb') as handle:
                    sizes.append(os.fstat(handle.fileno()).st_size)
                return True
            except FileNotFoundError:
                return False
        self.wait(snapshot)
        self.assertLessEqual(sizes[0],LIMIT)

    def test_a_dribbling_property_frame_cannot_extend_its_deadline(self):
        self.start()
        with socket.socket(socket.AF_UNIX) as slow:
            slow.settimeout(3);slow.connect(str(self.sockets/'property_service'))
            slow.sendall(struct.pack('<II',0x20001,100))
            start=time.monotonic()
            for _ in range(4):
                time.sleep(.55)
                try:slow.sendall(b'x')
                except BrokenPipeError:break
            self.assertEqual(slow.recv(16),b'')
            self.assertLess(time.monotonic()-start,2.8)
        self.assertEqual(self.prop('test.alive','yes'),0)
