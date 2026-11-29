"""Exercise modem socket liveness and serial backpressure without hardware."""
import os
from pathlib import Path
import pty
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "build/tools/flip-modemd.c"


@unittest.skipUnless(shutil.which("cc"), "native C compiler required")
class ModemLiveness(unittest.TestCase):
    def test_ims_confirmation_cannot_acknowledge_a_users_command(self):
        self.check_ims_confirmation(False)

    def test_separate_ims_and_notification_ports_preserve_response_ownership(self):
        self.check_ims_confirmation(True)

    def check_ims_confirmation(self, multiple_ports):
        with tempfile.TemporaryDirectory() as directory:
            binary, path = directory + "/modemd", directory + "/modem.sock"
            subprocess.run(["cc", "-O2", "-Wall", str(SOURCE), "-o", binary], check=True)
            master, slave = pty.openpty()
            ims_master, ims_slave = pty.openpty() if multiple_ports else (master, slave)
            noti_master, noti_slave = pty.openpty() if multiple_ports else (master, slave)
            stopping, confirmation, release = threading.Event(), threading.Event(), threading.Event()
            commands, routes = [], []

            def modem():
                pending = {fd: b"" for fd in (master, ims_master)}
                while not stopping.is_set():
                    for fd in select.select(list(pending), [], [], .1)[0]:
                        pending[fd] += os.read(fd, 4096)
                        while b"\r" in pending[fd]:
                            command, pending[fd] = pending[fd].split(b"\r", 1)
                            commands.append(command)
                            routes.append(fd)
                            if command == b"AT+CSQ":
                                os.write(noti_master, b'+EIMSPDN: "notify", -1, 1, "ims"\r\n'
                                         b'+EIMSPDN: "notify", 0, 1, "ims",1\r\n'
                                         b'+EIMSPDN: "notify", 0, 1, "ims",1\r\n')
                                os.write(master, b'+CSQ: 15,99\r\nOK\r\n')
                            elif command.startswith(b'AT+EIMSPDN="confirm"'):
                                confirmation.set()
                                release.wait(3)
                                os.write(ims_master, b"OK\r\n")
                            else:
                                os.write(master, b"+CPIN: READY\r\nOK\r\n")

            worker = threading.Thread(target=modem)
            argv = [binary, os.ttyname(slave), path]
            if multiple_ports:
                argv.extend(os.ttyname(fd) for fd in (ims_slave, slave, slave, noti_slave, noti_slave))
            process = subprocess.Popen(argv,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            worker.start()
            try:
                deadline = time.monotonic() + 3
                while not os.path.exists(path):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                with socket.socket(socket.AF_UNIX) as first, socket.socket(socket.AF_UNIX) as second:
                    first.settimeout(3)
                    first.connect(path)
                    first.sendall(b"AT+CSQ\n")
                    first.shutdown(socket.SHUT_WR)
                    response = b""
                    while part := first.recv(4096):
                        response += part
                    self.assertIn(b"+CSQ: 15,99\nOK\n", response)
                    self.assertTrue(confirmation.wait(3))
                    second.connect(path)
                    second.sendall(b"AT+CPIN?\n")
                    second.shutdown(socket.SHUT_WR)
                    second.settimeout(.1)
                    with self.assertRaises(TimeoutError):
                        second.recv(4096)
                    release.set()
                    second.settimeout(3)
                    response = b""
                    while part := second.recv(4096):
                        response += part
                    self.assertEqual(response, b"+CPIN: READY\nOK\n")
                    self.assertEqual(commands, [b"AT+CSQ", b'AT+EIMSPDN="confirm",0,0', b"AT+CPIN?"])
                    self.assertEqual(routes, [master, ims_master, master])
            finally:
                release.set()
                process.terminate()
                process.wait(timeout=3)
                stopping.set()
                worker.join(timeout=2)
                for fd in {master, slave, ims_master, ims_slave, noti_master, noti_slave}:
                    os.close(fd)

    def test_registration_mode_is_not_mistaken_for_service(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = Path(directory) / "registration.c"
            harness.write_text('''#define main modemd_main
#include "''' + str(SOURCE) + '''"
#undef main
static int check(int sim, int registration, int technology, int strength) {
    long pid; int actual_sim, actual_reg, actual_rat, rssi;
    FILE *f = fopen(radio_status, "r"); if (!f) return 0;
    int n = fscanf(f, "%ld %d %d %d %d", &pid, &actual_sim, &actual_reg, &actual_rat, &rssi);
    fclose(f); return n == 5 && actual_sim == sim && actual_reg == registration &&
        (technology < 0 || actual_rat == technology) && rssi == strength;
}
int main(int argc, char **argv) {
    snprintf(radio_status, sizeof radio_status, "%s", argv[1]);
    radio_line("+CPIN: READY");
    radio_line("+CEREG: 3,0,\\"5103\\",\\"013DE502\\",7,0,0");
    if (!check(1, 0, -1, 99)) return 1;
    radio_line("+CEREG: 1,\\"5103\\",\\"013DE502\\",7");
    if (!check(1, 1, 7, 99)) return 2;
    radio_line("+ECSQ: 15,50,-305,1,1,-54,-361,4096,26,13");
    if (!check(1, 1, 7, 15)) return 7;
    radio_line("+ECSQ: 255,255,1,1,1,1,1,4096,32767,-1");
    if (!check(1, 1, 7, 99)) return 8;
    radio_line("+CREG: 0");
    if (!check(1, 1, 7, 99)) return 3;
    radio_line("+CME ERROR: 10");
    if (!check(0, -1, -1, 99)) return 4;
    radio_line("+CPIN: NOT READY");
    if (!check(-1, -1, -1, 99)) return 5;
    radio_line("+CPIN: SIM PIN");
    if (!check(2, -1, -1, 99)) return 6;
    return 0;
}
''')
            binary = directory + "/registration"
            subprocess.run(["cc", "-O2", "-Wall", str(harness), "-o", binary], check=True)
            subprocess.run([binary, directory + "/status"], check=True, timeout=3)

    def test_unresponsive_client_does_not_hold_the_modem_forever(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = directory + "/modemd"
            path = directory + "/modem.sock"
            subprocess.run(["cc", "-O2", "-Wall", str(SOURCE), "-o", binary], check=True)
            master, slave = pty.openpty()
            stopping = threading.Event()

            def modem():
                pending = b""
                while not stopping.is_set():
                    if not select.select([master], [], [], .1)[0]:
                        continue
                    pending += os.read(master, 4096)
                    while b"\r" in pending:
                        command, pending = pending.split(b"\r", 1)
                        response = b"+CSQ: 15,99\r\nOK\r\n" if command == b"AT+CSQ" else b"OK\r\n"
                        os.write(master, response)

            worker = threading.Thread(target=modem)
            process = subprocess.Popen([binary, os.ttyname(slave), path],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            worker.start()
            try:
                deadline = time.monotonic() + 5
                while not os.path.exists(path):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                time.sleep(1.1)  # startup AT commands complete before the test
                duplicate = subprocess.run([binary, os.ttyname(slave), path], timeout=3,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.assertNotEqual(duplicate.returncode, 0)
                with socket.socket(socket.AF_UNIX) as idle, socket.socket(socket.AF_UNIX) as client:
                    idle.connect(path)
                    time.sleep(.1)
                    client.settimeout(5)
                    client.connect(path)
                    client.sendall(b"AT+CSQ\n")
                    client.shutdown(socket.SHUT_WR)
                    response = b""
                    while chunk := client.recv(4096):
                        response += chunk
                    self.assertIn(b"+CSQ: 15,99\nOK\n", response)
            finally:
                process.terminate()
                process.wait(timeout=3)
                stopping.set()
                worker.join(timeout=2)
                os.close(master)
                os.close(slave)

    def test_full_serial_buffer_waits_without_spinning(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = Path(directory) / "backpressure.c"
            harness.write_text('''#define main modemd_main
#include "''' + str(SOURCE) + '''"
#undef main
int main(void) {
    int fds[2]; char data[4096] = {0};
    if (pipe2(fds, O_NONBLOCK)) return 2;
    while (write(fds[1], data, sizeof data) > 0) {}
    mfd = fds[1];
    clock_t cpu = clock(); long long wall = now_ms();
    int result = write_to(mfd, "AT\\r");
    double used = (double)(clock() - cpu) / CLOCKS_PER_SEC;
    return !(result == -1 && now_ms() - wall >= 2700 && used < 0.5);
}
''')
            binary = directory + "/backpressure"
            subprocess.run(["cc", "-O2", "-Wall", str(harness), "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=6)


@unittest.skipUnless(shutil.which("cc"), "native C compiler required")
class ModemCommandClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work=tempfile.TemporaryDirectory(prefix='modem-client-build-')
        cls.binary=Path(cls.work.name)/'client';cls.partial=Path(cls.work.name)/'partial'
        flags=['cc','-O2','-Wall','-Wextra','-Werror','-DFLIP_MODEM_CLIENT_TIMEOUT_MS=500']
        subprocess.run([*flags,str(SOURCE),'-o',str(cls.binary)],check=True)
        wrapper=Path(cls.work.name)/'partial.c'
        wrapper.write_text('''#define _GNU_SOURCE
#include <unistd.h>
#include <sys/syscall.h>
#include <errno.h>
static ssize_t partial_write(int fd,const void *data,size_t size) {
 static unsigned calls;
 if(calls++%3==0){errno=EINTR;return -1;}
 return syscall(SYS_write,fd,data,size>3 ? 3:size);
}
#define write partial_write
#include "'''+str(SOURCE)+'''"
''')
        subprocess.run([*flags,str(wrapper),'-o',str(cls.partial)],check=True)

    @classmethod
    def tearDownClass(cls):cls.work.cleanup()

    def exchange(self,reply_chunks,request=b'AT+CSQ\n',binary=None,delay=0,argv=None):
        with tempfile.TemporaryDirectory(prefix='modem-client-') as directory:
            path=str(Path(directory)/'socket');received=bytearray();errors=[]
            listener=socket.socket(socket.AF_UNIX);listener.bind(path);listener.listen(1);listener.settimeout(2)
            def server():
                try:
                    with listener.accept()[0] as peer:
                        peer.settimeout(2)
                        while part:=peer.recv(4096):received.extend(part)
                        if delay:time.sleep(delay)
                        for chunk in reply_chunks:
                            peer.sendall(chunk)
                            if len(reply_chunks)>1:time.sleep(.02)
                except OSError as e:
                    if not isinstance(e,(BrokenPipeError,ConnectionResetError)):errors.append(e)
            worker=threading.Thread(target=server);worker.start()
            try:
                started=time.monotonic()
                result=subprocess.run([str(binary or self.binary),*(argv or ['-c-'])],input=request,
                    capture_output=True,env=dict(os.environ,FLIP_MODEM_SOCK=path),timeout=3)
                elapsed=time.monotonic()-started
                worker.join(timeout=2);self.assertFalse(worker.is_alive());self.assertFalse(errors)
                return result,bytes(received),elapsed
            finally:listener.close();worker.join(timeout=2)

    def test_private_stdin_and_fragmented_final_status(self):
        reply=[b'+RESULT: fixture\n',b'O',b'K',b'\r',b'\n']
        result,request,_=self.exchange(reply,b'AT+FLIPPIN=1234\r\n')
        self.assertEqual(request,b'AT+FLIPPIN=1234');self.assertEqual(result.returncode,0)
        self.assertEqual(result.stdout,b''.join(reply));self.assertEqual(result.stderr,b'')
        self.assertNotIn('1234',' '.join(result.args))

    def test_final_error_or_truncation_never_looks_successful(self):
        for reply in (b'not OK\n',b'OK\nERROR RIL 2\n',b'+CMGS: 3\nERROR\n',
                      b'OK\ntruncated',b'OK\x00extra\n',b'OK',b''):
            with self.subTest(reply=reply):
                result,_,_=self.exchange([reply]);self.assertNotEqual(result.returncode,0)
        result,_,_=self.exchange([b'x'*600+b'\nOK\n\n'])
        self.assertEqual(result.returncode,0)

    def test_short_writes_and_eintr_preserve_request_and_output(self):
        reply=b'+RESULT: fixture\nOK\n'
        result,request,_=self.exchange([reply],b'AT+CSQ',binary=self.partial)
        self.assertEqual((request,result.stdout,result.returncode),(b'AT+CSQ',reply,0))

    def test_bad_stdin_is_refused_without_connecting_or_echoing_values(self):
        for raw in (b'',b'\n',b'AT\0private',b'AT\nSECOND',b'AT\tprivate',b'AT\x7fprivate',b'x'*4096):
            with self.subTest(raw=raw[:10]):
                result=subprocess.run([str(self.binary),'-c-'],input=raw,capture_output=True,
                    env=dict(os.environ,FLIP_MODEM_SOCK='/nonexistent/client-test-socket'),timeout=2)
                self.assertEqual(result.returncode,2);self.assertEqual(result.stdout,b'');self.assertEqual(result.stderr,b'')
        result,request,_=self.exchange([b'OK\n'],b'x'*4095+b'\n')
        self.assertEqual(len(request),4095);self.assertEqual(result.returncode,0)

    def test_existing_argv_mode_uses_the_same_status_parser(self):
        result,request,_=self.exchange([b'O',b'K\n'],argv=['-c','AT+CSQ'])
        self.assertEqual(request,b'AT+CSQ');self.assertEqual(result.returncode,0)

    def test_unresponsive_backend_is_bounded(self):
        result,_,elapsed=self.exchange([],delay=1)
        self.assertNotEqual(result.returncode,0);self.assertLess(elapsed,.85)


if __name__ == "__main__":
    unittest.main()
