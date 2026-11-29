"""Real property-reader regression: full files, chunk edges, and last value wins."""
import ctypes
import socket
import struct
import time
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class PropertyReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-props-')
        lib = Path(cls.build.name) / 'props.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-ffreestanding', '-DFLIP_PROPS_HOST_TEST',
                        '-Wall', '-Wextra', '-Werror', '-o', str(lib), str(ROOT/'build/tools/propshim.c')], check=True)
        cls.lib = ctypes.CDLL(str(lib))
        cls.lib.flip_props_lookup.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        cls.lib.flip_props_lookup.restype = ctypes.c_int

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def lookup(self, data, name='vendor.test'):
        with tempfile.NamedTemporaryFile() as file:
            file.write(data); file.flush()
            output = ctypes.create_string_buffer(92)
            size = self.lib.flip_props_lookup(file.name.encode(), name.encode(), output)
            return size, output.value

    def test_values_after_old_64k_window_are_visible(self):
        data = b'vendor.test=old\n' + b'noise.key=value\n'*12000 + b'vendor.test=new\n'
        self.assertEqual(self.lookup(data), (3, b'new'))

    def test_chunk_boundaries_and_final_unterminated_line(self):
        for offset in range(4080, 4105):
            with self.subTest(offset=offset):
                data = b'#' + b'x'*(offset-2) + b'\n' + b'vendor.test=last'
                self.assertEqual(self.lookup(data), (4, b'last'))

    def test_empty_values_missing_names_and_similar_prefixes(self):
        self.assertEqual(self.lookup(b'vendor.test=old\nvendor.test.extra=wrong\nvendor.test=\n'), (0, b''))
        self.assertEqual(self.lookup(b'vendor.test.extra=wrong\n'), (-1, b''))

    def test_long_lines_and_value_bounds(self):
        self.assertEqual(self.lookup(b'vendor.test='+b'x'*5000+b'\n'), (91, b'x'*91))
        self.assertEqual(self.lookup(b'#'+b'x'*10000+b'\nvendor.test=ok\n'), (2, b'ok'))


class VendorLogFloor(unittest.TestCase):
    """liblog's own level keys answer at least the collector's level: a record it would drop is never sent."""
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-log-floor-')
        lib = Path(cls.build.name) / 'props.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-ffreestanding', '-DFLIP_PROPS_HOST_TEST',
                        '-Wall', '-Wextra', '-Werror', '-o', str(lib), str(ROOT/'build/tools/propshim.c')], check=True)
        cls.lib = ctypes.CDLL(str(lib))
        # getattr: a "__name" attribute inside a class body would be name-mangled.
        cls.property_get = getattr(cls.lib, '__system_property_get')
        cls.property_get.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        cls.property_find = getattr(cls.lib, '__system_property_find')
        cls.property_find.argtypes = [ctypes.c_char_p]
        cls.property_find.restype = ctypes.c_void_p
        cls.lib.flip_props_paths.argtypes = [ctypes.c_char_p, ctypes.c_char_p]

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-log-floor-')
        self.run_props = Path(self.tmp.name)/'run'; self.defaults = Path(self.tmp.name)/'defaults'
        self.run_props.write_text('')
        self.defaults.write_text('persist.log.tag.AT=I\npersist.log.tag.MTKSST=D\npersist.log.tag.Quiet=S\n'
                                 'persist.log.tag.Loud=E\nvendor.other=I\n')
        # The library keeps the pointers: the buffers must live as long as the test.
        self.paths = [ctypes.create_string_buffer(str(path).encode()) for path in (self.run_props, self.defaults)]
        self.lib.flip_props_paths(*self.paths)

    def tearDown(self):
        self.tmp.cleanup()

    def get(self, name):
        value = ctypes.create_string_buffer(92)
        size = self.property_get(name.encode(), value)
        return value.value.decode() if size or value.value else None

    def test_default_collector_level_raises_every_lower_answer(self):
        for key in ('log.tag', 'persist.log.tag', 'persist.log.tag.AT', 'persist.log.tag.MTKSST'):
            with self.subTest(key=key):
                self.assertEqual(self.get(key), 'W')
        self.assertEqual(self.get('persist.log.tag.Quiet'), 'S')        # stricter stock answers stay
        self.assertEqual(self.get('persist.log.tag.Loud'), 'E')
        self.assertEqual(self.get('vendor.other'), 'I')                 # other properties are untouched

    def test_tags_without_keys_stay_absent_and_use_the_global_answer(self):
        self.assertIsNone(self.property_find(b'log.tag.Unlisted'))
        self.assertIsNone(self.property_find(b'persist.log.tag.Unlisted'))
        self.assertIsNotNone(self.property_find(b'log.tag'))

    def test_the_collector_level_is_followed_at_runtime(self):
        self.run_props.write_text('flip.debug.log_level=3\n')
        self.assertEqual(self.get('log.tag'), 'D')
        self.assertEqual(self.get('persist.log.tag.AT'), 'I')
        self.assertEqual(self.get('persist.log.tag.MTKSST'), 'D')
        self.run_props.write_text('flip.debug.log_level=2\n')
        self.assertEqual(self.get('persist.log.tag'), 'V')
        self.run_props.write_text('flip.debug.log_level=9\nlog.tag=T\n')  # invalid level: the collector's default
        self.assertEqual(self.get('log.tag'), 'W')


class PropertyService(unittest.TestCase):
    def test_repeated_updates_compact_and_failed_updates_report_failure(self):
        with tempfile.TemporaryDirectory(prefix='flip-property-service-') as directory:
            root = Path(directory); binary = root/'shim'; props = root/'props'; sockets = root/'sockets'
            subprocess.run(['cc', '-O1', '-g', '-fsanitize=address,undefined', '-Wall', '-Wextra', '-Werror', '-o', str(binary),
                            str(ROOT/'build/tools/android-shim.c')], check=True)
            props.write_text('vendor.keep=first\n'+'vendor.repeat=old\n'*6000+'vendor.keep=last\n')
            process = subprocess.Popen([binary, sockets, props], stdout=subprocess.DEVNULL)
            try:
                end = time.monotonic()+3
                while not (sockets/'property_service').exists():
                    self.assertIsNone(process.poll()); self.assertLess(time.monotonic(), end); time.sleep(.01)
                def setprop(key, value):
                    with socket.socket(socket.AF_UNIX) as client:
                        client.settimeout(2); client.connect(str(sockets/'property_service'))
                        key=key.encode(); value=value.encode()
                        client.sendall(struct.pack('<II',0x20001,len(key))+key+struct.pack('<I',len(value))+value)
                        return struct.unpack('<I',client.recv(4))[0]
                for i in range(100): self.assertEqual(setprop('vendor.repeat', str(i)), 0)
                self.assertLess(props.stat().st_size, 100)
                self.assertIn('vendor.keep=last', props.read_text())
                self.assertIn('vendor.repeat=99', props.read_text())
                self.assertEqual(setprop('bad=name','x'),0x10)
                self.assertEqual(setprop('vendor.bad\0name','x'),0x10)
                self.assertEqual(setprop('vendor.repeat','bad\0value'),0x14)
                self.assertEqual(setprop('vendor.repeat','bad\nvalue'),0x14)
                self.assertIn('vendor.repeat=99',props.read_text())
                # The same framed client feeds a value through stdin, never argv.
                def client(key, value, path=None):
                    return subprocess.run([binary,'--property',key,str(path or sockets/'property_service')],
                                          input=value,capture_output=True,timeout=3)
                for key,value in (('vendor.cli',b'kept\n'),('vendor.empty',b'\n'),('vendor.'+'x'*248,b'x'*91+b'\n')):
                    result=client(key,value);self.assertEqual(result.returncode,0,result.stderr)
                    self.assertEqual(result.stdout+result.stderr,b'')
                    self.assertIn(key+'='+value.rstrip(b'\n').decode(),props.read_text())
                snapshot=props.read_bytes()
                for key,value in (('bad=name',b'value\n'),('x'*256,b'value\n'),('vendor.cli',b''),
                                  ('vendor.cli',b'x'*92+b'\n'),('vendor.cli',b'bad\0value\n'),
                                  ('vendor.cli',b'bad\nvalue\n'),('vendor.cli',b'bad\rvalue\n')):
                    result=client(key,value);self.assertEqual(result.returncode,2,result.stderr)
                    self.assertEqual(props.read_bytes(),snapshot)
                self.assertEqual(client('vendor.cli',b'other\n',sockets/'absent').returncode,1)
                with subprocess.Popen([binary,'--property','vendor.cli',str(sockets/'property_service')],
                                      stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as stalled:
                    try:
                        began=time.monotonic()
                        self.assertEqual(setprop('vendor.not_blocked','yes'),0)  # stdin is read before connecting
                        self.assertEqual(stalled.wait(timeout=3),2)
                        self.assertLess(time.monotonic()-began,2.8)
                    finally:
                        if stalled.poll() is None:stalled.kill();stalled.wait()
                props.unlink(); props.mkdir()
                self.assertEqual(setprop('vendor.repeat','write failure'),0x24)
                self.assertEqual(client('vendor.cli',b'not saved\n').returncode,1)
            finally:
                process.terminate(); process.wait(timeout=3)


class PropertyWait(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-property-wait-')
        cls.binary = str(Path(cls.build.name)/'shim')
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-o',cls.binary,
                        str(ROOT/'build/tools/android-shim.c')], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-wait-')
        self.addCleanup(self.tmp.cleanup)
        self.props = Path(self.tmp.name)/'props'

    def waiter(self, timeout=500):
        process = subprocess.Popen([self.binary,'--wait-property',str(self.props),'vendor.ready','1',str(timeout)])
        self.addCleanup(lambda: (process.kill(),process.wait()) if process.poll() is None else None)
        return process

    def test_existing_value_and_exact_last_key(self):
        self.props.write_text('vendor.ready.extra=1\nvendor.ready=1\nvendor.ready=0\n')
        self.assertEqual(self.waiter(80).wait(timeout=1), 1)
        self.props.write_text('noise=unrelated\n'*10000+'vendor.ready=1\n')
        self.assertEqual(self.waiter(0).wait(timeout=1), 0)

    def test_atomic_rename_wakes_without_an_idle_poll(self):
        self.props.write_text('vendor.ready=0\n')
        process = self.waiter(1000)
        time.sleep(.04)
        def voluntary():
            return int(next(line.split(':')[1] for line in Path(f'/proc/{process.pid}/status').read_text().splitlines()
                            if line.startswith('voluntary_ctxt_switches:')))
        before = voluntary(); time.sleep(.12)
        self.assertLessEqual(voluntary()-before, 2)
        replacement = self.props.with_suffix('.new'); replacement.write_text('vendor.ready=1\n')
        replacement.replace(self.props)
        self.assertEqual(process.wait(timeout=1), 0)

    def test_missing_snapshot_can_be_created_later(self):
        process = self.waiter(); time.sleep(.03)
        self.props.write_text('vendor.ready=1\n')
        self.assertEqual(process.wait(timeout=1), 0)

    def test_missing_value_times_out(self):
        self.props.write_text('vendor.other=1\n')
        start = time.monotonic()
        self.assertEqual(self.waiter(120).wait(timeout=1), 1)
        self.assertLess(time.monotonic()-start, .5)

    def test_fifo_does_not_block_the_deadline(self):
        os.mkfifo(self.props)
        self.assertEqual(self.waiter(100).wait(timeout=1), 1)

    def test_invalid_deadline_is_rejected(self):
        for value in ('-1','60001','oops'):
            self.assertEqual(self.waiter(value).wait(timeout=1), 2)


class CachedFiles(unittest.TestCase):
    """The two property files are kept parsed in memory: an unchanged file is not read again, a change (an append, or
    a replacement by rename, as every writer does it) is seen by the next question, and the answers are those of the
    direct reader for any file."""
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-props-cache-')
        lib = Path(cls.build.name) / 'props.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-ffreestanding', '-DFLIP_PROPS_HOST_TEST',
                        '-Wall', '-Wextra', '-Werror', '-o', str(lib), str(ROOT/'build/tools/propshim.c')], check=True)
        cls.lib = ctypes.CDLL(str(lib))
        cls.lib.flip_props_lookup.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        cls.lib.flip_props_cached.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        cls.lib.flip_props_paths.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        cls.lib.flip_props_loads.restype = ctypes.c_uint
        cls.property_get = getattr(cls.lib, '__system_property_get')
        cls.property_get.argtypes = [ctypes.c_char_p, ctypes.c_char_p]

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-props-cache-')
        self.run_props = Path(self.tmp.name)/'run'; self.defaults = Path(self.tmp.name)/'defaults'
        self.defaults.write_text('ro.build=stock\nshadowed=default\n')
        self.paths = [ctypes.create_string_buffer(str(path).encode()) for path in (self.run_props, self.defaults)]
        self.lib.flip_props_paths(*self.paths)

    def tearDown(self):
        self.tmp.cleanup()

    def replace(self, text):
        """As android-shim writes: a new file renamed over the old one."""
        staged = Path(str(self.run_props) + '.new'); staged.write_text(text); os.replace(staged, self.run_props)

    def cached(self, name):
        out = ctypes.create_string_buffer(128)
        size = self.lib.flip_props_cached(name.encode(), out)
        return None if size < 0 else out.value.decode()

    def direct(self, name):
        out = ctypes.create_string_buffer(128)
        size = self.lib.flip_props_lookup(str(self.run_props).encode(), name.encode(), out)
        return None if size < 0 else out.value.decode()

    def get(self, name):
        out = ctypes.create_string_buffer(92)
        self.property_get(name.encode(), out)
        return out.value.decode()

    def test_an_unchanged_file_is_read_once(self):
        self.replace('a=1\nb=2\n')
        before = self.lib.flip_props_loads()
        for _ in range(5000):
            self.assertEqual(self.cached('a'), '1')
        self.assertEqual(self.lib.flip_props_loads() - before, 1)
        self.replace('a=3\nb=2\n')
        self.assertEqual(self.cached('a'), '3'); self.assertEqual(self.cached('b'), '2')
        self.assertEqual(self.lib.flip_props_loads() - before, 2)              # one more read for the change, not two

    def test_every_change_is_seen_by_the_next_question(self):
        for i in range(500):                                                    # same size every time
            self.replace(f'a={i % 10}\n')
            self.assertEqual(self.cached('a'), str(i % 10))
        with open(self.run_props, 'a') as file:                                  # as the init script writes: appended
            file.write('later=yes\na=last\n')
        self.assertEqual(self.cached('later'), 'yes'); self.assertEqual(self.cached('a'), 'last')   # the last line wins
        os.unlink(self.run_props)
        self.assertIsNone(self.cached('a'))                                      # gone: not answered from memory
        self.replace('a=back\n')
        self.assertEqual(self.cached('a'), 'back')

    def test_property_get_goes_through_both_files(self):
        self.replace('shadowed=runtime\nempty=\n')
        self.assertEqual(self.get('ro.build'), 'stock'); self.assertEqual(self.get('shadowed'), 'runtime')
        self.assertEqual(self.get('empty'), ''); self.assertEqual(self.get('absent'), '')
        before = self.lib.flip_props_loads()
        for _ in range(2000):
            self.get('ro.build'); self.get('persist.log.tag.NoSuchTag')
        self.assertEqual(self.lib.flip_props_loads(), before)                   # 4000 questions, no file read
        self.defaults.write_text('ro.build=other\n'); os.utime(self.defaults, ns=(1, 1))
        self.assertEqual(self.get('ro.build'), 'other')

    def test_answers_equal_the_direct_reader_for_any_file(self):
        import random, string
        random.seed(20261120)
        alphabet = string.ascii_letters + string.digits + '._-= #'
        for _ in range(120):
            names = [''.join(random.choice(string.ascii_lowercase + '._') for _ in range(random.randint(1, 40)))
                     for _ in range(random.randint(0, 40))]
            lines = []
            for _ in range(random.randint(0, 90)):
                kind = random.random()
                if kind < 0.7 and names:
                    lines.append(random.choice(names) + '=' + ''.join(random.choice(alphabet)
                                 for _ in range(random.choice((0, 1, 5, 30, 91, 92, 200, 600)))))
                elif kind < 0.8: lines.append('#' + random.choice(names or ['x']) + '=commented')
                elif kind < 0.9: lines.append('no equal sign')
                else: lines.append('')
            self.replace('\n'.join(lines) + ('' if random.random() < 0.3 else '\n'))
            for name in names + ['missing.name', 'a']:
                self.assertEqual(self.cached(name), self.direct(name), name)

    def test_readers_and_a_writer_together(self):
        import threading
        self.replace('a=0\n')
        wrong, stop = [], threading.Event()
        def reader():
            while not stop.is_set():
                value = self.cached('a')
                if value not in '0123456789' or len(value) != 1: wrong.append(value)
        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads: thread.start()
        for i in range(1500): self.replace(f'a={i % 10}\n')
        stop.set()
        for thread in threads: thread.join()
        self.assertEqual(wrong, [])
