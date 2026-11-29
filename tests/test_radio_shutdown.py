"""Bounded native shutdown client against real, fragmented Unix socket peers."""
import os
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RadioShutdownClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-shutdown-build-')
        cls.binary = str(Path(cls.build.name)/'shutdown')
        helper = Path(cls.build.name)/'audio'
        helper.write_text('#!/usr/bin/python3\nimport json,os,sys,time\n'
                          'open(os.environ["FLIP_TEST_AUDIO_PREP"],"w").write(json.dumps(sys.argv[1:]))\n'
                          'time.sleep(float(os.environ.get("FLIP_TEST_AUDIO_DELAY","0")))\n')
        helper.chmod(0o755)
        cls.power_helper=Path(cls.build.name)/'power'
        cls.power_helper.write_text('#!/usr/bin/python3\nimport json,os,sys,time\n'
                          'open(os.environ["FLIP_TEST_POWER_LOG"],"w").write(json.dumps({"args":sys.argv[1:],"pid":os.getpid(),"marker":os.path.exists(os.environ["FLIP_RADIO_SHUTDOWN_MARKER"])}))\n'
                          'time.sleep(float(os.environ.get("FLIP_TEST_POWER_DELAY","0")))\n'
                          'sys.exit(int(os.environ.get("FLIP_TEST_POWER_EXIT","0")))\n')
        cls.power_helper.chmod(0o755)
        subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-DFLIP_SHUTDOWN_CLIENT_MS=400', '-DFLIP_SHUTDOWN_AUDIO_MS=200',
                        '-DFLIP_SHUTDOWN_AUDIO_HELPER="'+str(helper)+'"', '-o', cls.binary,
                        '-DFLIP_SHUTDOWN_POWER_HELPER="'+str(cls.power_helper)+'"', '-DFLIP_SHUTDOWN_POWER_MS=120',
                        str(ROOT/'build/tools/flip-radio-shutdown.c')], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-shutdown-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'radio'
        self.marker = Path(self.tmp.name)/'stopping'
        self.env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path),
                        FLIP_RADIO_SHUTDOWN_MARKER=str(self.marker),
                        FLIP_TEST_AUDIO_PREP=str(Path(self.tmp.name)/'audio-prep'),
                        FLIP_TEST_POWER_LOG=str(Path(self.tmp.name)/'power-log'),runlevel='2',RUNLEVEL='2')

    def invoke(self):
        return subprocess.run([self.binary], env=self.env, capture_output=True,
                              text=True, timeout=2)

    def exchange(self, replies):
        errors = []
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(self.path)); server.listen()
            server.settimeout(2)
            def serve():
                try:
                    with server.accept()[0] as connection:
                        connection.settimeout(2)
                        request = b''
                        while chunk := connection.recv(128): request += chunk
                        self.assertEqual(request, b'AT+FLIPSHUTDOWN\n')
                        for chunk, delay in replies:
                            time.sleep(delay)
                            if chunk: connection.sendall(chunk)
                except BrokenPipeError:
                    pass  # Expected when the bounded client gives up.
                except Exception as error:
                    errors.append(error)
            worker = threading.Thread(target=serve); worker.start()
            try:
                result = self.invoke()
            finally:
                worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            if errors: raise errors[0]
        self.assertTrue(self.marker.exists())
        self.assertEqual(json.loads(Path(self.env['FLIP_TEST_AUDIO_PREP']).read_text()), ['idle'])
        return result

    def test_absent_backend_is_already_stopped_and_prevents_restart(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0)
        self.assertIn('already stopped', result.stdout)
        self.assertTrue(self.marker.exists())
        self.assertFalse(Path(self.env['FLIP_TEST_AUDIO_PREP']).exists())

    def test_a_planted_marker_is_replaced_never_written_through(self):
        """/run/flip-radio-shutdown is root's own file (flip-run-file.h): a link another user planted there is
        removed and the marker made anew; what it named is untouched."""
        target = Path(self.tmp.name)/'elsewhere'; target.write_text('precious\n')
        self.marker.symlink_to(target)
        result = self.invoke()
        self.assertEqual(result.returncode, 0)
        self.assertFalse(self.marker.is_symlink()); self.assertTrue(self.marker.is_file())
        self.assertEqual(target.read_text(), 'precious\n')
        self.assertIn('removed', result.stderr)

    def test_fragmented_success_response(self):
        result = self.exchange([(b'O', .01), (b'K\n', .01)])
        self.assertEqual(result.returncode, 0)

    def test_error_cannot_be_hidden_by_a_later_ok(self):
        result = self.exchange([(b'ERROR incomplete\nOK\n', 0)])
        self.assertEqual(result.returncode, 1)

    def test_early_socket_close_is_not_success(self):
        self.assertEqual(self.exchange([]).returncode, 1)

    def test_stale_socket_is_not_success(self):
        with socket.socket(socket.AF_UNIX) as server: server.bind(str(self.path))
        self.assertEqual(self.invoke().returncode, 1)

    def test_no_response_cannot_stall_shutdown(self):
        start = time.monotonic()
        self.assertEqual(self.exchange([(b'', .55)]).returncode, 1)
        self.assertLess(time.monotonic()-start, .85)

    def test_stalled_audio_peer_does_not_block_radio_poweroff(self):
        self.env['FLIP_TEST_AUDIO_DELAY'] = '2'
        start = time.monotonic()
        result = self.exchange([(b'OK\n', 0)])
        self.assertEqual(result.returncode, 0)
        self.assertIn('audio shutdown peer timed out', result.stdout)
        self.assertLess(time.monotonic()-start, .6)

    def test_stop_record_uses_actual_rc_level_even_without_a_modem(self):
        for level in ('0','1','6'):
            with self.subTest(level=level):
                self.env.update(runlevel=level,RUNLEVEL='2')
                result=self.invoke()
                self.assertEqual(result.returncode,0,result.stdout)
                row=json.loads(Path(self.env['FLIP_TEST_POWER_LOG']).read_text())
                self.assertEqual(row['args'],['--stop',level]);self.assertTrue(row['marker'])
                self.assertIn('shutdown provenance ready',result.stdout)
                self.assertIn('radio already stopped',result.stdout)

    def test_manual_or_invalid_runlevel_never_creates_a_stop_record(self):
        for level in ('2','S','06','6x','-1'):
            with self.subTest(level=level):
                self.env.update(runlevel=level,RUNLEVEL='6')
                self.assertEqual(self.invoke().returncode,0)
                self.assertFalse(Path(self.env['FLIP_TEST_POWER_LOG']).exists())
        self.env.update(runlevel='',RUNLEVEL='6');self.assertEqual(self.invoke().returncode,0)
        self.assertEqual(json.loads(Path(self.env['FLIP_TEST_POWER_LOG']).read_text())['args'],['--stop','6'])

    def test_failed_stop_record_cannot_suppress_radio_shutdown(self):
        self.env.update(runlevel='6',FLIP_TEST_POWER_EXIT='4')
        result=self.exchange([(b'OK\n',0)])
        self.assertEqual(result.returncode,0)
        self.assertIn('shutdown provenance unavailable',result.stdout)
        self.assertIn('radio shutdown complete',result.stdout)

    def test_stalled_stop_record_is_bounded_and_reaped(self):
        self.env.update(runlevel='6',FLIP_TEST_POWER_DELAY='2')
        start=time.monotonic();result=self.invoke()
        self.assertEqual(result.returncode,0);self.assertLess(time.monotonic()-start,.5)
        self.assertIn('shutdown provenance timed out',result.stdout)
        pid=json.loads(Path(self.env['FLIP_TEST_POWER_LOG']).read_text())['pid']
        self.assertFalse(Path('/proc/'+str(pid)).exists())

    def test_absent_optional_stop_helper_does_not_block_shutdown(self):
        self.env.update(runlevel='6')
        mode=self.power_helper.stat().st_mode
        self.power_helper.chmod(0o600)
        try:self.assertEqual(self.invoke().returncode,0)
        finally:self.power_helper.chmod(mode)
        self.assertFalse(Path(self.env['FLIP_TEST_POWER_LOG']).exists())

    def test_help_and_unexpected_arguments_are_readonly(self):
        self.env.update(runlevel='6')
        for arguments,code in [(['--help'],0),(['--version'],2),(['stop'],2),(['--help','extra'],2)]:
            with self.subTest(arguments=arguments):
                result=subprocess.run([self.binary,*arguments],env=self.env,capture_output=True,text=True,timeout=1)
                self.assertEqual(result.returncode,code)
                self.assertIn('usage:',result.stdout+result.stderr)
                self.assertFalse(self.marker.exists())
                self.assertFalse(Path(self.env['FLIP_TEST_POWER_LOG']).exists())
