"""Real rescue callers through the actual ARM Busybox PTY, never a phone."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('console_fixture', Path(__file__).with_name('test_rescue_console.py'))
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)
SOURCE = Path(os.environ.get('FLIP_RESCUE_CALLER_SOURCE', ROOT/'tools/flip'))


def deny_commands():
    return {name: '#!/bin/sh\necho "unexpected real operation denied" >&2\nexit 97\n'
            for name in ('git', 'reboot', 'poweroff', 'halt', 'shutdown', 'adb', 'ssh', 'sudo', 'ip', 'lsusb')}


listener_present = console.listener_present       # one reading of the kernel's socket table for both files


def free_port():
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        return reservation.getsockname()[1]


@unittest.skipUnless(shutil.which('qemu-arm') and (ROOT/'build/busybox.static').is_file(),
                     'actual rescue Busybox and qemu-arm required')
class RescueCallers(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='rescue-callers-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_real_reboot_dispatch_replies_before_fake_reboot(self):
        marker = self.root/'reboot-request.json'
        commands = deny_commands()
        commands['reboot2'] = ("#!/usr/bin/python3\nimport json,sys,time\nfrom pathlib import Path\n" +
                              'target=Path(' + repr(str(marker)) + ')\n' +
                              'temporary=target.with_suffix(".tmp")\n' +
                              'temporary.write_text(json.dumps({"at":time.monotonic(),"args":sys.argv[1:]}))\n' +
                              'temporary.replace(target)\n')
        with console.pty_console(applets=('setsid', 'sleep'), commands=commands) as session:
            tool = console.private_tool(session.root, '\nflip_state() { echo rescue; }\n', source=SOURCE)
            env = dict(session.env, FLIP_RESCUE_PORT=str(session.port), FLIP_RESCUE_WAIT='1')
            requested = time.monotonic()
            result = console.guarded_run([str(tool), 'reboot', 'recovery'], env)
            replied = time.monotonic()
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'', b''))
            self.assertFalse(marker.exists(), 'reboot ran before successful controller reply')
            deadline = replied + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists(), 'detached reboot did not survive console close')
            request = json.loads(marker.read_text())
            self.assertEqual(request['args'], ['recovery'])
            self.assertGreaterEqual(request['at'] - requested, 2.8)
            self.assertGreater(request['at'], replied)

    def start_screenshot_server(self, session, framebuffer, port, shorten=False):
        lines = [line.strip() for line in SOURCE.read_text().splitlines()
                 if 'flip_rescue_' in line and 'nc -l -p 5555' in line]
        self.assertEqual(len(lines), 1, 'screenshot startup statement must be unique')
        statement = lines[0].replace('-p 5555', f'-p {port}')
        if shorten:
            # Do not synthesize a bound if production removed it.
            statement = re.sub(r'timeout -k [0-9]+ [0-9]+ (?=nc\b)', 'timeout -k 1 2 ', statement)
        tool = console.private_tool(session.root, source=SOURCE)
        script = 'source ' + shlex.quote(str(tool.with_name('flip-lib.sh'))) + '\ndev=' + shlex.quote(str(framebuffer)) + '\n' + statement + '\n'
        env = dict(session.env, FLIP_IP='127.0.0.1', FLIP_RESCUE_PORT=str(session.port), FLIP_RESCUE_WAIT='1')
        result = console.guarded_run(['bash', '-s'], env, script.encode())
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        time.sleep(.15)  # allow the completed control PTY to hang up first
        deadline = time.monotonic() + .8
        while not listener_present(port) and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(listener_present(port), 'screenshot server died with its console')

    def test_extracted_screenshot_start_survives_console_and_transfers_exact_bytes(self):
        framebuffer = self.root/'fake-fb'
        expected = bytes(range(256)) * 2048
        framebuffer.write_bytes(expected)
        port = free_port()
        with console.pty_console(applets=('setsid', 'timeout', 'nc'), commands=deny_commands()) as session:
            self.start_screenshot_server(session, framebuffer, port)
            with socket.create_connection(('127.0.0.1', port), timeout=3) as client:
                received = bytearray()
                while len(received) < len(expected):
                    data = client.recv(min(65536, len(expected) - len(received)))
                    self.assertTrue(data, 'screenshot server closed before the complete framebuffer')
                    received.extend(data)
                self.assertEqual(bytes(received), expected)
                client.shutdown(socket.SHUT_RDWR)
            deadline = time.monotonic() + 2
            while listener_present(port) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(listener_present(port))

    def test_extracted_screenshot_start_is_bounded_without_a_client(self):
        framebuffer = self.root/'fake-fb'
        framebuffer.write_bytes(b'not a real framebuffer')
        port = free_port()
        with console.pty_console(applets=('setsid', 'timeout', 'nc'), commands=deny_commands()) as session:
            self.start_screenshot_server(session, framebuffer, port, shorten=True)
            deadline = time.monotonic() + 4
            while listener_present(port) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(listener_present(port), 'production screenshot producer has no effective deadline')


if __name__ == '__main__':
    unittest.main(verbosity=2)
