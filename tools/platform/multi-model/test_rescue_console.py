"""Shared rescue-console contracts. Every TCP connection stays on loopback."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import unittest
import signal
import socket
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
HELPER_SOURCE = Path(os.environ.get("FLIP_RESCUE_HELPER_SOURCE", ROOT / "tools/flip-lib.sh"))
HELPER = re.search(r"^flip_rescue_sh\(\) \{.*?^\}", HELPER_SOURCE.read_text(), re.M | re.S).group()
records = []
# The loopback fixture stands in for the phone's USB link; flip_link (the real check) is tested on its own below.
LINK_STUB = 'flip_link() { return 0; }\n'


def invoke(command, port, env=None, wait='1', timeout=16):
    environment = dict(os.environ, FLIP_IP='127.0.0.1', FLIP_RESCUE_PORT=str(port), FLIP_RESCUE_WAIT=wait)
    if env:
        environment.update(env)
    script = LINK_STUB + HELPER + '\nflip_rescue_sh ' + shlex.quote(command)
    return guarded_run(['bash', '-s'], environment, script.encode(), timeout)


def guarded_run(arguments, environment, input_data=None, timeout=16):
    # Older helpers invoke nc directly. Keep even a must-fail baseline run
    # on this test's loopback peer, rather than localhost's real TCP23.
    with tempfile.TemporaryDirectory(prefix="console-nc-guard-") as folder:
        guard = Path(folder) / "nc"
        guard.write_text("""#!/usr/bin/python3
import os, socket, sys
if sys.argv[1:] != ['127.0.0.1', '23']: raise SystemExit('non-fixture nc refused')
line = sys.stdin.buffer.readline()
with socket.create_connection(('127.0.0.1', int(os.environ['FLIP_RESCUE_PORT'])), timeout=3) as peer:
    peer.sendall(line); peer.shutdown(socket.SHUT_WR)
    while chunk := peer.recv(65536):
        view = memoryview(chunk)
        while view:
            count = os.write(1, view); view = view[count:]
""")
        guard.chmod(0o755)
        environment['PATH'] = folder + os.pathsep + environment.get('PATH', os.defpath)
        return subprocess.run(arguments, input=input_data, env=environment, capture_output=True, timeout=timeout)


def private_tool(temporary, library_suffix='', source=None):
    """Copy dispatch and library, pinning their only destination to loopback."""
    copied = temporary/'host-tools'
    copied.mkdir()
    tool = copied/'flip'
    tool.write_bytes((ROOT/'tools/flip' if source is None else source).read_bytes())
    tool.chmod(0o755)
    library = (ROOT/'tools/flip-lib.sh').read_text()
    library = re.sub(r'^flip_rescue_sh\(\) \{.*?^\}', lambda match: HELPER, library, count=1, flags=re.M | re.S)
    assert library.count('FLIP_IP=172.16.42.1\n') == 1
    library = library.replace('FLIP_IP=172.16.42.1\n', 'FLIP_IP=127.0.0.1\n', 1)
    (copied/'flip-lib.sh').write_text(library + '\n' + LINK_STUB + library_suffix)
    return tool


def dispatch_case(temporary, port, environment):
    """Exercise the real tools/flip dispatch without any state/network helpers."""
    tool = private_tool(temporary)
    env = dict(environment, FLIP_RESCUE_PORT=str(port), FLIP_RESCUE_WAIT='1')
    result = guarded_run([str(tool), 'rescue-sh', "printf 'DISPATCH\\n'; exit 7"], env)
    assert result.returncode == 7 and result.stdout == b'DISPATCH\n' and not result.stderr, result
    records.append({'case': 'real tools/flip rescue-sh dispatch', 'returncode': 7, 'stdout_bytes': 9})
    print('real tools/flip rescue-sh dispatch PASS', flush=True)


def telnetd_bytes(data):
    """What Busybox telnetd sends for PTY output under -opost: the bytes, with IAC doubled."""
    return data.replace(b'\xff', b'\xff\xff')


def fake_case(label, command='printf data', *, echo=True, fragmented=False,
              body=b'data', code=0, missing=False, no_start=False, premature=False):
    errors, observed = [], {}
    stop = threading.Event()
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(4)
        def serve():
            try:
                peer, _ = server.accept()
                with peer:
                    peer.settimeout(4)
                    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    def char():
                        while True:
                            value = peer.recv(1)
                            if not value:
                                raise EOFError('fixture peer closed')
                            if value != b'\xff':
                                return value
                            verb = peer.recv(1)
                            if verb == b'\xff':
                                return verb
                            assert verb in (b'\xfe', b'\xfc'), verb
                            peer.recv(1)
                    prelude = b''
                    while not prelude.endswith(b'\n'):
                        prelude += char()
                    assert len(prelude) < 512, len(prelude)
                    begin = re.search(rb'FLIP_BEGIN_[a-f0-9]+', prelude).group()
                    end = re.search(rb'FLIP_END_[a-f0-9]+', prelude).group()
                    size = int(re.search(rb'head -c ([0-9]+)', prelude).group(1))
                    # The banner and the echoed prelude come before stty -opost (CR LF); the frames after it.
                    if echo:
                        peer.sendall(b'Welcome\r\n/ # ' + prelude.rstrip(b'\n') + b'\r\n')
                    if no_start:
                        stop.wait(12)
                        return
                    if premature:
                        peer.sendall(b'\n' + begin + b'\n\n' + end + b':0\n')
                        try:
                            while peer.recv(8192):
                                pass
                        except ConnectionResetError:
                            pass
                        return
                    def send(data):
                        if fragmented:
                            for value in data:
                                peer.sendall(bytes((value,)))
                                time.sleep(.001)
                        else:
                            peer.sendall(data)
                    if fragmented:
                        # WILL ECHO, DO suppress-go-ahead, and subnegotiation.
                        send(b'\xff\xfb\x01\xff\xfd\x03\xff\xfa\x18\x00ignored\xff\xf0')
                    send(b'\n' + begin + b'\n')
                    payload = b''.join(char() for _ in range(size))
                    assert base64.decodebytes(payload) == command.encode(), 'command bytes changed'
                    observed['payload_bytes'] = size
                    output = body(end) if callable(body) else body
                    observed['expected_output'] = output.hex()
                    ending = b'' if missing else b'\n' + end + b':' + str(code).encode() + b'\n'
                    send(telnetd_bytes(output + ending))
            except Exception as error:
                errors.append(repr(error))
        thread = threading.Thread(target=serve)
        thread.start()
        try:
            result = invoke(command, server.getsockname()[1], wait='0')
        finally:
            stop.set()
            thread.join(5)
        assert not thread.is_alive() and not errors, errors
    if no_start or premature or missing:
        assert result.returncode == 125, (label, result)
        if premature:
            assert b'before all command bytes' in result.stderr, result.stderr
        if no_start:
            assert b'deadline expired' in result.stderr, result.stderr
        if missing:
            assert b'closed before completion' in result.stderr, result.stderr
            assert result.stdout == bytes.fromhex(observed['expected_output']), result.stdout
    else:
        assert result.returncode == code, (label, result.returncode, result.stderr)
        assert result.stdout == bytes.fromhex(observed['expected_output']), (label, result.stdout)
        assert not result.stderr, result.stderr
    records.append({'case': label, 'returncode': result.returncode, 'stdout_bytes': len(result.stdout),
                    'stderr': result.stderr.decode(), **observed})
    print(label, 'PASS', flush=True)


def protocol_cases():
    fake_case('echo on')
    fake_case('echo off', echo=False)
    fake_case('remote failure', body=b'problem\n', code=7)
    fake_case('fragmented IAC and markers', fragmented=True, body=b'\xff\x00\rX\n')
    fake_case('marker text is output', body=lambda end: b'prefix ' + end + b':0 not-frame\n' + end + b':1-extra\ntail')
    fake_case('missing marker', body=b'partial-output', missing=True)
    fake_case('premature completion', command='#' + 'x' * 200000, premature=True)
    fake_case('absolute deadline, zero wait compatible', no_start=True)


def stop_tagged_workers(token):
    """Detached caller jobs need ownership-based cleanup, not only killpg."""
    needle = ('FLIP_CONSOLE_PROOF_OWNER=' + token).encode()
    for path in Path('/proc').glob('[0-9]*/environ'):
        try:
            pid = int(path.parent.name)
            before = (path.parent/'stat').read_text().rsplit(')', 1)[1].split()[19]
            if pid <= 1 or pid == os.getpid() or needle not in path.read_bytes().split(b'\0'):
                continue
            after = (path.parent/'stat').read_text().rsplit(')', 1)[1].split()[19]
            if before == after:
                os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError, IndexError):
            continue


@contextmanager
def pty_console(applets=(), commands=None):
    """Actual ARM telnetd/PTY with private helpers and owned-job cleanup."""
    with tempfile.TemporaryDirectory(prefix='rescue-console-pty-proof-') as directory:
        temporary = Path(directory)
        binaries = temporary/'bin'
        binaries.mkdir()
        for applet in dict.fromkeys(('sh', 'stty', 'head', 'base64', 'mktemp', 'rm', 'cat', *applets)):
            path = binaries/applet
            path.write_text('#!/bin/sh\nexec ' + shlex.join(['/usr/bin/qemu-arm', str(ROOT/'build/busybox.static'), applet]) + ' "$@"\n')
            path.chmod(0o755)
        for name, text in (commands or {}).items():
            path = binaries/name
            path.write_text(text)
            path.chmod(0o755)
        login = temporary/'login'
        login.write_text("#!/bin/sh\nexport PS1='/ # '\n[ ! -e " + shlex.quote(str(temporary/'echo-off')) + ' ] || stty -echo\nexec ' +
                         shlex.join(['/usr/bin/qemu-arm', str(ROOT/'build/busybox.static'), 'sh', '-i']) + '\n')
        login.chmod(0o755)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        token = secrets.token_hex(16)
        environment = dict(os.environ, PATH=str(binaries) + os.pathsep + os.defpath,
                           FLIP_CONSOLE_PROOF_OWNER=token)
        server = subprocess.Popen(['/usr/bin/qemu-arm', str(ROOT/'build/busybox.static'), 'telnetd', '-F', '-b', '127.0.0.1',
                                   '-p', str(port), '-l', str(login), '-f', '/dev/null'], env=environment,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
        try:
            # The server runs under qemu: a fixed pause was too short on a loaded host (2026-11-21, 16 suites at
            # once: "rescue transport: Connection refused"). Wait for its listening socket itself, without
            # connecting (a connection would be a console session).
            deadline = time.monotonic() + 10
            while not listener_present(port) and server.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            if not listener_present(port):
                raise RuntimeError('the console server did not start listening')
            yield SimpleNamespace(root=temporary, binaries=binaries, env=environment, port=port)
        finally:
            try:
                os.killpg(server.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            server.communicate(timeout=5)
            stop_tagged_workers(token)


def listener_present(port):
    """A socket listens on PORT, by the kernel's own table (no connection is made)."""
    for table in ('tcp', 'tcp6'):
        for line in Path('/proc/net', table).read_text().splitlines()[1:]:
            fields = line.split()
            if int(fields[1].split(':')[1], 16) == port and fields[3] == '0A':
                return True
    return False


def real_pty_cases():
    with pty_console() as console:
            for label, command, expected, code in [
                    ('PTY no trailing newline', 'printf abc', b'abc', 0),
                    ('PTY trailing newline', "printf 'line\\n'", b'line\n', 0),
                    ('PTY binary output', "printf '\\377\\000\\rX\\n'", b'\xff\x00\rX\n', 0),
                    ('PTY CR-NUL, CRLF and tab untranslated', "printf '\\r\\000a\\r\\nb\\tc\\n'", b'\r\x00a\r\nb\tc\n', 0),
                    # The old helper piped the script into sh: a command reading stdin ate the rest of its
                    # own script and the call still returned 0 with nothing run.
                    ('PTY stdin cannot consume the script', 'cat\n#' + 'x' * 20000 + '\nprintf AFTER', b'AFTER', 0),
                    ('PTY remote failure', 'printf problem; exit 7', b'problem', 7),
                    ('PTY empty command', '', b'', 0),
                    ('PTY initial echo off', 'printf OFF', b'OFF', 0),
                    ('PTY >4k command', '#' + 'x' * 20000 + '\nprintf LONG-OK', b'LONG-OK', 0),
                    ('PTY large duplex command/output', 'head -c 1048576 /dev/zero\n#' + 'x' * 3000000, b'\0' * 1048576, 0)]:
                if label == 'PTY initial echo off':
                    (console.root/'echo-off').touch()
                result = invoke(command, console.port, env=console.env, wait='5', timeout=20)
                assert result.returncode == code and result.stdout == expected and not result.stderr, (
                    label, result.returncode, len(result.stdout), result.stderr)
                records.append({'case': label, 'returncode': code, 'command_bytes': len(command), 'stdout_bytes': len(expected)})
                print(label, 'PASS', flush=True)
            dispatch_case(console.root, console.port, console.env)


class RescueConsole(unittest.TestCase):
    def test_no_connection_without_the_usb_link(self):
        # Without the link the phone's address can route elsewhere: nothing may be sent, not even a connect.
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0)); server.listen(1); server.settimeout(0.5)
            port = server.getsockname()[1]
            environment = dict(os.environ, FLIP_IP='127.0.0.1', FLIP_RESCUE_PORT=str(port), FLIP_RESCUE_WAIT='1')
            script = 'flip_link() { return 1; }\n' + HELPER + "\nflip_rescue_sh 'echo leaked'"
            result = subprocess.run(['bash', '-s'], input=script.encode(), env=environment, capture_output=True,
                                    timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn(b'leaked', result.stdout)
            with self.assertRaises(socket.timeout):
                server.accept()

    def test_framing_status_and_deadline_on_loopback(self):
        protocol_cases()

    @unittest.skipUnless(shutil.which("qemu-arm") and (ROOT/"build/busybox.static").is_file(),
                         "actual rescue Busybox and qemu-arm required")
    def test_actual_busybox_pty_binary_long_command_and_duplex(self):
        real_pty_cases()


if __name__ == "__main__":
    unittest.main(verbosity=2)
