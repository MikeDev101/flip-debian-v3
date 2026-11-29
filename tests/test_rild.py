"""Exercise the real Unix adapter with a fake RIL callback implementation."""
import os
import json
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools/telephony"))
from radio_fixture import wait_for_listener



class StockRadioAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra",
                        "-Werror", "-pthread", "-o", str(cls.binary),
                        str(ROOT / "build/tools/flip-rild.c"), str(ROOT / "tools/telephony/signal/signal_level.c"), str(ROOT / "tools/telephony/signal/data_registration.c"), str(ROOT / "tools/telephony/sar/wifi_sar.c")], check=True)
        cls.modem_client = Path(cls.build.name) / "flip-modemd"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.modem_client),
                        str(ROOT / "build/tools/flip-modemd.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-")
        self.path = Path(self.directory.name) / "radio.sock"
        self.env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path),
                        FLIP_SMS_INBOX=str(Path(self.directory.name) / "inbox"),
                        FLIP_RADIO_SHUTDOWN_MARKER=str(Path(self.directory.name)/"shutting-down"))
        self.process = subprocess.Popen([self.binary], env=self.env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def restart(self,**environment):
        self.process.terminate();self.process.wait(timeout=5)
        self.process=subprocess.Popen([self.binary],env=dict(self.env,**environment))
        deadline=time.monotonic()+5
        while True:
            self.assertIsNone(self.process.poll())
            self.assertLess(time.monotonic(),deadline)
            try:
                with self.connect():pass
                return
            except (FileNotFoundError,ConnectionRefusedError):time.sleep(.01)

    def connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        try:
            s.connect(str(self.path))
        except BaseException:
            s.close()
            raise
        return s

    def request(self, data):
        with self.connect() as s:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while True:
                try:
                    chunk = s.recv(4096)
                except ConnectionResetError:
                    if not reply:
                        raise
                    break  # oversized input can leave unread bytes at close
                if not chunk:
                    break
                reply += chunk
            return reply

    def set_calls(self, fixture):
        self.assertTrue(self.request(b"AT+TESTCALLS="+fixture+b"\n").endswith(b"OK\n"))
        self.assertTrue(self.request(b"AT+CLCC\n").endswith(b"OK\n"))

    def start_tone(self,index,digit):
        reply=self.request(f"AT+FLIPDTMFSTART={index},{digit}\n".encode())
        self.assertRegex(reply,rb"^\+FLIPDTMF: [0-9]+\nOK\n$")
        return reply.splitlines()[0].split()[-1]

    def stop_tone(self,handle):
        return self.request(b"AT+FLIPDTMFSTOP="+handle+b"\n")

    def dtmf_events(self):
        lines=Path(str(self.path)+".events").read_bytes().splitlines()
        return [line.partition(b" TEST DTMF ")[2] for line in lines if b" TEST DTMF " in line]

    def test_dtmf_pairs_stock_requests_for_all_keypad_digits(self):
        self.assertEqual(self.request(b"AT+FLIPDTMF?\n"), b"+FLIPDTMF: 1\nOK\n")
        self.set_calls(b"3:0")
        events=Path(str(self.path)+".events").read_bytes().splitlines()
        call=[line.split(b",",1)[1] for line in events if b" +FLIPCALLID: 3," in line][-1]
        expected=[]
        for digit in "0123456789*#":
            handle=self.start_tone(3,digit)
            self.assertEqual(self.request(b"AT+FLIPDTMFSTART=3,4\n"),b"ERROR tone busy\n")
            self.assertEqual(self.request(b"AT+FLIPHOLD="+call+b"\n"),b"ERROR call action busy\n")
            self.assertEqual(self.stop_tone(b"99999"),b"ERROR tone ended\n")
            self.assertEqual(self.stop_tone(handle),b"OK\n")
            self.assertEqual(self.stop_tone(handle),b"OK\n")
            expected.extend([b"start "+digit.encode(),b"stop"])
        self.assertEqual(self.dtmf_events(),expected)

    def test_dtmf_requires_a_connected_index_and_one_digit(self):
        for fixture in (b"",b"1:1",b"1:2",b"1:3",b"1:4",b"1:5",b"3:0"):
            self.set_calls(fixture)
            self.assertEqual(self.request(b"AT+FLIPDTMFSTART=1,2\n"),b"ERROR no connected call\n")
        for argument in (b"",b"0,1",b"01,1",b"33,1",b"3,",b"3,12",b"3,A",b"3,;",b"3,1;ATA"):
            self.assertEqual(self.request(b"AT+FLIPDTMFSTART="+argument+b"\n"),b"ERROR invalid tone\n")
        self.assertEqual(self.dtmf_events(),[])

    def wait_tone_stop(self):
        deadline=time.monotonic()+2
        while b"stop" not in self.dtmf_events() and time.monotonic()<deadline:
            time.sleep(.005)
        self.assertIn(b"stop",self.dtmf_events())

    def test_dtmf_stops_if_call_ends_before_key_release(self):
        self.set_calls(b"1:0")
        handle=self.start_tone(1,"#")
        self.set_calls(b"")
        self.wait_tone_stop()
        self.assertEqual(self.stop_tone(handle),b"OK\n")
        self.assertEqual(self.dtmf_events(),[b"start #",b"stop"])

    def test_dtmf_stops_if_release_client_disappears(self):
        self.set_calls(b"1:0")
        handle=self.start_tone(1,"5")
        self.wait_tone_stop()
        self.assertEqual(self.stop_tone(handle),b"OK\n")
        self.assertEqual(self.dtmf_events(),[b"start 5",b"stop"])

    def test_dtmf_timeout_sends_stop_without_reusing_start_token(self):
        self.restart(FLIP_TEST_DTMF="hold")
        self.set_calls(b"1:0")
        self.assertEqual(self.request(b"AT+FLIPDTMFSTART=1,1\n"),b"ERROR tone unconfirmed\n")
        self.wait_tone_stop()
        self.assertEqual(self.request(b"AT+FLIPDTMFSTART=1,2\n"),b"ERROR tone busy\n")
        self.assertEqual(self.request(b"AT+CSQ\n"),b"+CSQ: 17,99\nOK\n")
        self.assertEqual(self.request(b"AT+TESTDTMFREPLY\n"),b"OK\n")
        self.assertEqual(self.request(b"AT+FLIPDTMFSTART=1,3\n"),b"ERROR tone unconfirmed\n")
        self.assertEqual([v for v in self.dtmf_events() if v.startswith(b"start")],[b"start 1",b"start 3"])

    def test_deferred_restore_request_is_owned_by_adapter(self):
        self.assertEqual(self.request(b'AT+FLIPRESTORE\n'),b'OK\n')
        self.assertEqual(self.request(b'AT+CSQ\n'),b'+CSQ: 17,99\nOK\n')

    def test_response_and_failure_are_distinct(self):
        self.assertEqual(self.request(b"AT+CSQ\n"), b"+CSQ: 17,99\nOK\n")
        self.assertEqual(self.request(b"AT+FAIL\n"), b"ERROR RIL 2\n")

    def test_framework_connection_and_emergency_classification_are_read_only(self):
        state=json.loads(self.request(b'AT+FLIPECC=911\n').splitlines()[0])
        self.assertTrue(state['candidate']);self.assertEqual(state['connected'],1)
        self.assertFalse(json.loads(self.request(b'AT+FLIPECC=933\n').splitlines()[0])['candidate'])
        events=Path(str(self.path)+'.events').read_text()
        self.assertIn('TEST framework connection 0 1',events)
        self.assertNotIn('TEST emergency dial ',events)

    def test_emergency_only_command_requires_exact_live_match_and_honors_guard(self):
        number = "+15550100779"
        self.restart(FLIP_TEST_ECCLIST=number)
        query = self.request(f"AT+FLIPECC={number}\n".encode())
        state = json.loads(query.splitlines()[0])
        self.assertEqual((state["candidate"], state["admission"]), (True, 1))
        request = f"AT+FLIPECCDIAL={number}\n".encode()
        self.assertIn(b"invalid emergency dial", self.request(request.replace(b"\n", b";\n")))
        self.assertIn(b"not an emergency number", self.request(request.replace(b"779", b"778")))

        guard = Path(str(self.path) + ".dial-guard")
        guard.write_text(f"flip-dial-guard 1\ncall {number}\nend\n")
        guard.chmod(0o600)
        self.assertEqual(self.request(request), b"ERROR not allowed\n")
        events = Path(str(self.path) + ".events")
        self.assertNotIn("TEST emergency dial", events.read_text())
        guard.unlink()
        self.assertEqual(self.request(request), b"OK\n")
        self.assertEqual(events.read_text().count(f"TEST emergency dial {number} "), 1)

    def test_emergency_submission_rejects_an_overlapping_typed_or_legacy_retry(self):
        number = "+15550100779"
        gate = Path(self.directory.name) / "ecc-gate"
        gate.touch()
        self.restart(FLIP_TEST_ECCLIST=number, FLIP_TEST_ECC_SUBMIT_GATE=str(gate))
        events = Path(str(self.path) + ".events")
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.request, f"AT+FLIPECCDIAL={number}\n".encode())
            try:
                until = time.monotonic() + 2
                while f"TEST emergency dial {number} " not in events.read_text():
                    self.assertLess(time.monotonic(), until)
                    time.sleep(.01)
                for command in (f"ATD{number};", f"AT+FLIPECCDIAL={number}"):
                    self.assertIn(b"dial in progress", self.request(f"{command}\n".encode()))
            finally:
                gate.unlink()
            self.assertEqual(first.result(timeout=3), b"OK\n")
        self.assertEqual(events.read_text().count(f"TEST emergency dial {number} "), 1)

    def test_call_helper_submits_emergency_without_audio_and_keeps_legacy_order(self):
        number = "+15550100779"
        self.restart(FLIP_TEST_ECCLIST=number)
        scratch = Path(self.directory.name)
        client = scratch / "flip-modemd"
        client.symlink_to(self.modem_client)
        audio_log = scratch / "audio.log"
        for name, script in {
            "flip-modem": '#!/bin/sh\n[ "$1" = at ] || exit 2\nexec flip-modemd -c "$2"\n',
            "flip-audio-native": '#!/bin/sh\nprintf "%s\\n" "$*" >> "$TEST_AUDIO_LOG"\nexit 1\n',
        }.items():
            executable = scratch / name
            executable.write_text(script)
            executable.chmod(0o700)
        env = dict(self.env, PATH=f"{scratch}:{os.environ['PATH']}", TEST_AUDIO_LOG=str(audio_log))
        helper = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-call"

        def dial(destination):
            return subprocess.run([sys.executable, helper, "dial", destination], env=env,
                                  capture_output=True, text=True, timeout=5)

        events = Path(str(self.path) + ".events")
        self.assertEqual(dial(number).stdout, "OK\n")
        self.assertFalse(audio_log.exists())
        self.assertEqual(events.read_text().count(f"TEST emergency dial {number} "), 1)
        self.assertIn("Call audio unavailable", dial("+15550100100").stderr)
        self.assertEqual(audio_log.read_text(), "call receiver\n")

        self.restart(FLIP_TEST_ECCLIST=number, FLIP_TEST_ECC_REFUSED="1")
        self.assertIn("Call request failed", dial(number).stderr)
        self.assertEqual(audio_log.read_text(), "call receiver\n")
        self.assertEqual(events.read_text().count(f"TEST emergency dial {number} "), 2)

        client.unlink()
        client.write_text('#!/bin/sh\nprintf \'{"candidate":true}\\nOK\\n\'\n')
        client.chmod(0o700)
        self.assertIn("Call audio unavailable", dial(number).stderr)
        self.assertEqual(audio_log.read_text(), "call receiver\ncall receiver\n")

    def test_fragmented_client_and_half_close(self):
        with self.connect() as s:
            s.sendall(b"AT+CP")
            time.sleep(.03)
            s.sendall(b"IN?")
            s.shutdown(socket.SHUT_WR)
            response = b""
            while chunk := s.recv(4096):
                response += chunk
        self.assertEqual(response, b"+CPIN: READY\nOK\n")

    def test_idle_client_cannot_hold_radio_indefinitely(self):
        with self.connect() as s:
            start = time.monotonic()
            self.assertIn(b"ERROR", s.recv(4096))
            self.assertLess(time.monotonic() - start, 3)
        self.assertIn(b"OK", self.request(b"AT\n"))

    def test_an_idle_client_does_not_block_another_command(self):
        with self.connect():
            start = time.monotonic()
            self.assertIn(b"OK", self.request(b"AT+CSQ\n"))
            self.assertLess(time.monotonic() - start, .5)

    def test_invalid_and_oversized_input(self):
        for data in (b"", b"NO\n", b"AT\0+CSQ\n", b"AT" + b"X" * 1022):
            with self.subTest(data=data[:12]):
                self.assertEqual(self.request(data), b"ERROR invalid or incomplete command\n")

    def test_single_owner_does_not_unlink_live_socket(self):
        competitor = subprocess.run([self.binary], env=self.env, timeout=3)
        self.assertEqual(competitor.returncode, 1)
        self.assertIn(b"OK", self.request(b"AT\n"))

    def test_status_tracks_registered_lte(self):
        self.request(b"AT+CEREG?\n")
        self.request(b"AT+CSQ\n")
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status, [str(self.process.pid), "1", "1", "7", "17","4"])

    def test_unchanged_status_is_not_rewritten(self):
        """Each rewrite is a create, close and rename in /run that wakes the dark GUI's journal watch."""
        status = Path(str(self.path) + ".status")
        self.request(b"AT+CEREG?\n")
        self.request(b"AT+CSQ\n")
        published = status.stat()
        for command in (b"AT+CEREG?\n", b"AT+CSQ\n", b"AT+CEREG?\n"):
            self.request(command)
            self.assertEqual(status.stat().st_ino, published.st_ino)
        self.assertEqual(sorted(p.name for p in status.parent.glob(status.name + "*")), [status.name])
        status.unlink()                                          # removed by someone else: published again
        self.request(b"AT+CEREG?\n")
        self.assertEqual(status.read_text().split(), [str(self.process.pid), "1", "1", "7", "17", "4"])
        self.request(b'AT+TESTLINE=+CEREG: 3,0\n')            # a real change is published at once
        self.assertEqual(status.read_text().split()[2], "0")

    def test_legacy_network_registration_and_roaming_are_visible(self):
        self.request(b'AT+TESTLINE=+CEREG: 3,0\n')
        self.request(b'AT+TESTLINE=+CGREG: 3,5,"5103","013DE502",2,"00",0,0\n')
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[2:4], ["5", "2"])
        self.request(b'AT+TESTLINE=+CGREG: 3,0\n')
        self.request(b'AT+TESTLINE=+CREG: 1,"0001","000002",0\n')
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[2:4], ["1", "0"])
        self.request(b'AT+TESTLINE=+CEREG: 1,"5103","013DE502",7\n')
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[2:4], ["1", "7"])

    def assert_sim_read(self, reply, application):
        line, status = reply.splitlines()
        self.assertEqual(status, b"OK")
        result = json.loads(line)
        self.assertRegex(result["session"], r"^[1-9][0-9]*-[0-9]+$")
        self.assertEqual({k: v for k, v in result.items() if k != "session"},
                         {"sw1": 144, "sw2": 0, "data": "C1D7", "application": application})
        return result["session"]

    def test_stock_sim_read_commands_use_the_selected_app_and_correct_paths(self):
        session = None
        for command, args in (
            ("6FC7,meta", "6FC7 C0 3F007FFF 0 0 15"),
            ("6FC9,record,1,5", "6FC9 B2 3F007FFF 1 4 5"),
            ("6F17,record,2,30", "6F17 B2 3F007F20 2 4 30"),
            ("6F16,data,3", "6F16 B0 3F007F20 0 0 3"),
            ("6F38,data,12", "6F38 B0 3F007FFF 0 0 12"),
        ):
            with self.subTest(command=command):
                reply=self.request(f"AT+FLIPSIMREAD={command}\n".encode())
                observed = self.assert_sim_read(reply, 2)
                if session is not None:
                    self.assertEqual(observed, session)
                session = observed
                self.assertIn("TEST SIM read "+args,Path(str(self.path)+".events").read_text())
        self.assertNotIn("C1D7",Path(str(self.path)+".events").read_text())
        self.restart(FLIP_TEST_SIM_APP="plain")
        plain = self.assert_sim_read(self.request(b"AT+FLIPSIMREAD=6F40,record,1,34\n"), 1)
        self.assertNotEqual(plain, session)
        self.assertIn("TEST SIM read 6F40 B2 3F007F10 1 4 34",Path(str(self.path)+".events").read_text())

    def test_stock_sim_read_rejects_other_operations_before_accessing_the_sim(self):
        for command in ("6F07,data,9","6FC7,write,1,30","6F16,record,1,2",
                        "6FC9,record,0,5","6FC9,record,256,5","6FC9,record,1,0",
                        "6F38,data,256","6F38,data,-1","6F38,data,12junk","6F388,meta","6F16,meta,0"):
            with self.subTest(command=command):
                reply=self.request(f"AT+FLIPSIMREAD={command}\n".encode())
                self.assertEqual(reply,b"ERROR invalid SIM read\n")
        self.assertNotIn("TEST sim application query",Path(str(self.path)+".events").read_text())

    def test_stock_sim_read_rejects_nonready_apps_and_nonhex_responses(self):
        for mode in ("locked","absent","cdma"):
            with self.subTest(mode=mode):
                self.restart(FLIP_TEST_SIM_APP=mode)
                self.assertEqual(self.request(b"AT+FLIPSIMREAD=6FC7,meta\n"),b"ERROR SIM read unavailable\n")
                self.assertNotIn("TEST SIM read",Path(str(self.path)+".events").read_text())
        self.restart(FLIP_TEST_SIM_READ_DATA="123")
        self.assertEqual(self.request(b"AT+FLIPSIMREAD=6FC7,meta\n"),b"ERROR SIM read unavailable\n")

    def test_optional_sim_timeout_preserves_radio_and_waits_out_late_callback(self):
        for stage in ("application", "file"):
            with self.subTest(stage=stage):
                self.restart(FLIP_TEST_SIM_READ_HOLD=stage)
                command=b"AT+FLIPSIMREAD=6F38,meta\n"
                events=Path(str(self.path)+".events")
                marker=b"TEST SIM read held"
                previous=events.read_bytes().count(marker)
                with self.connect() as pending:
                    pending.sendall(command)
                    pending.shutdown(socket.SHUT_WR)
                    deadline=time.monotonic()+1
                    while events.read_bytes().count(marker)==previous:
                        self.assertLess(time.monotonic(),deadline)
                        time.sleep(.005)
                    self.assertEqual(self.request(command),b"ERROR SIM read busy\n")
                    self.assertTrue(self.request(b"AT+CLCC\n").endswith(b"OK\n"))
                    self.assertEqual(pending.recv(256),b"ERROR SIM read unavailable\n")
                self.assertIsNone(self.process.poll())
                self.assertIn(f"ERROR SIM {stage} read timed out".encode(),events.read_bytes())
                self.assertEqual(self.request(command),b"ERROR SIM read busy\n")
                self.assertTrue(self.request(b"AT+TESTSIMREADREPLY\n").endswith(b"OK\n"))
                valid=self.request(command)
                self.assert_sim_read(valid, 2)
                self.assertNotIn(b"C1D7",events.read_bytes())
                self.assertTrue(self.request(b"AT+CLCC\n").endswith(b"OK\n"))

    def test_optional_sim_read_discards_a_result_across_a_sim_change(self):
        for stage in ("application", "file"):
            with self.subTest(stage=stage):
                self.restart(FLIP_TEST_SIM_READ_HOLD=stage)
                command = b"AT+FLIPSIMREAD=6F38,meta\n"
                events = Path(str(self.path) + ".events")
                marker = b"TEST SIM read held"
                previous = events.read_bytes().count(marker)
                with self.connect() as pending:
                    pending.sendall(command)
                    pending.shutdown(socket.SHUT_WR)
                    deadline = time.monotonic() + 1
                    while events.read_bytes().count(marker) == previous:
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.005)
                    self.assertTrue(self.request(b"AT+TESTSIMCHANGE\n").endswith(b"OK\n"))
                    self.assertTrue(self.request(b"AT+TESTSIMREADREPLY\n").endswith(b"OK\n"))
                    self.assertEqual(pending.recv(256), b"ERROR SIM read unavailable\n")
                before = self.assert_sim_read(self.request(command), 2)
                self.assertTrue(self.request(b"AT+TESTSIMCHANGE\n").endswith(b"OK\n"))
                after = self.assert_sim_read(self.request(command), 2)
                self.assertNotEqual(before, after)
                self.assertNotIn(b"C1D7", events.read_bytes())

    def test_sim_removal_clears_previous_registration(self):
        self.request(b'AT+CEREG?\n')
        self.request(b'AT+TESTLINE=+CPIN: SIM PIN\n')
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[1:4], ["2", "-1", "-1"])
        self.request(b'AT+TESTLINE=+CPIN: READY\n')
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[2], "-1")

    def test_incoming_sms_is_saved_before_successful_ack(self):
        self.assertIn(b"OK", self.request(b"AT+TESTSMS\n"))
        messages = list((Path(self.directory.name) / "inbox").glob("*.pdu"))
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].stat().st_mode & 0o777, 0o600)
        self.assertTrue(messages[0].read_text().strip().startswith("00000A91"))
        events = Path(str(self.path) + ".events").read_text()
        self.assertLess(events.index("+FLIPSMS: stored"), events.index("TEST SMS ACK accepted"))

    def test_unfinished_receipt_temporaries_are_settled_at_start(self):
        # save_incoming's temporaries left by a crash or power cut, settled before the radio boots, by name only: one
        # holding the whole PDU line (fsynced before its link) is published as a spool file and handed to the store
        # once the radio asked for SMS readiness; a cut-short, empty or non-PDU one and the memory probe's are removed
        inbox = Path(self.directory.name) / "inbox"; inbox.mkdir(exist_ok=True)
        outside = Path(self.directory.name) / "outside"; outside.write_text("keep\n")
        before = {p.name for p in inbox.glob("*.pdu")}
        (inbox / ".incoming-AbC123").write_text("0011\n")                       # complete: recovered
        (inbox / ".incoming-z9Y8x7").write_text("0011")                         # no newline: cut short
        (inbox / ".incoming-Cut7ch").write_text("0011223")                      # cut short, a PDU without its end
        (inbox / ".incoming-Emp7y0").write_text("")                             # empty
        (inbox / ".incoming-N0tHex").write_text("00zz\n")                       # not a PDU
        (inbox / ".incoming-0dd123").write_text("001\n")                        # odd number of digits
        (inbox / ".memory-check-Qw3rT5").write_text("0011\n")
        (inbox / ".incoming-XyZ789").symlink_to(outside)
        (inbox / ".incoming-Dir456").mkdir()
        kept = [".incoming-abc", ".incoming-ABCDEFG", "x.incoming-ABC123", ".incoming-AB_123", ".memory-check-AB",
                ".memory-check-ABCDEFG",
                "1700000000-1-n0.r0123456789abcdef.pdu"]
        for name in kept: (inbox / name).write_text("0011\n")
        journal = Path(str(self.path) + ".events")
        offset = len(journal.read_bytes())
        self.restart(FLIP_TEST_BOOT_SEQUENCE="ready")
        events = journal.read_bytes()[offset:].decode()
        self.assertEqual(sum("unfinished receipt" in line for line in events.splitlines()), 1)
        self.assertLess(events.index("+FLIPSMS: recovered 1 unfinished receipts, removed 6 unfinished receipt temporaries"),
                        events.index("TEST boot radio power"))
        self.assertLess(events.index("+FLIPSMS: framework readiness requested"),
                        events.index("+FLIPSMS: recovered receipts handed to the store"))
        recovered = [p for p in inbox.glob("*.pdu") if p.name not in before and p.name not in kept]
        self.assertEqual([p.read_text() for p in recovered], ["0011\n"])
        self.assertRegex(recovered[0].name, r"^[0-9]+-[0-9]+-n[0-9]+\.r[0-9a-f]{16}\.pdu$")
        self.assertEqual(sorted(p.name for p in inbox.iterdir()),
                         sorted(kept + [".incoming-XyZ789", ".incoming-Dir456", recovered[0].name]))
        self.assertTrue((inbox / ".incoming-XyZ789").is_symlink())
        self.assertEqual(outside.read_text(), "keep\n")
        self.assertTrue((inbox / ".incoming-Dir456").is_dir())
        # a text received after start is saved (and acknowledged) as before
        self.assertIn(b"OK", self.request(b"AT+TESTSMS\n"))
        self.assertEqual(len(list(inbox.glob("*.pdu"))), 3)
        self.assertIn("TEST SMS ACK accepted", journal.read_bytes()[offset:].decode())
        # nothing left to remove: no event at the next start
        offset = len(journal.read_bytes())
        self.restart()
        later = journal.read_bytes()[offset:].decode()
        self.assertNotIn("unfinished receipt", later)
        self.assertNotIn("recovered receipts", later)

    def test_unfinished_receipt_temporaries_not_removed_are_reported(self):
        journal = Path(str(self.path) + ".events")
        real = Path(self.directory.name) / "real"; real.mkdir()
        (real / ".incoming-AbC123").write_text("0011\n")
        linked = Path(self.directory.name) / "linked"; linked.symlink_to(real)
        offset = len(journal.read_bytes())
        self.restart(FLIP_SMS_INBOX=str(linked))       # a spool reached through a link is not cleaned
        self.assertIn("ERROR unfinished receipt temporaries not checked", journal.read_bytes()[offset:].decode())
        self.assertTrue((real / ".incoming-AbC123").exists())
        if os.geteuid() == 0: return                   # root removes from a read-only directory
        real.chmod(0o500)
        try:
            offset = len(journal.read_bytes())
            self.restart(FLIP_SMS_INBOX=str(real))
            self.assertIn("ERROR unfinished receipt temporaries: 0 recovered, 0 removed, 1 kept",
                          journal.read_bytes()[offset:].decode())
            self.assertTrue((real / ".incoming-AbC123").exists())
        finally:
            real.chmod(0o700)

    def test_lte_signal_does_not_use_unknown_gsm_strength(self):
        self.request(b"AT+CEREG?\n")
        self.request(b"AT+TESTLTE\n")
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[-1], "3")

    def test_stock_mtk_108_byte_signal_layout(self):
        self.request(b"AT+CEREG?\n")
        self.request(b"AT+TESTMTKLTE\n")
        status = Path(str(self.path) + ".status").read_text().split()
        self.assertEqual(status[-1], "4")

    def signal(self):
        return json.loads(self.request(b'AT+FLIPSIGNALSTATE\n').splitlines()[0])

    def wait_signal(self,level,earfcn=None):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            state=self.signal()
            if state['level']==level and (earfcn is None or state['earfcn']==earfcn):return state
            time.sleep(.01)
        self.fail('Signal level did not update: '+str(state))

    def test_carrier_boost_uses_typed_data_registration_and_updates_on_channel_change(self):
        self.request(b'AT+CEREG?\n');self.request(b'AT+TESTSIGNAL=7,108,9,200\n')
        self.wait_signal(3)
        config=Path(str(self.path)+'.signal-conf')
        config.write_text('lte_rsrp -115 -105 -95 -85\nlte_params 1\nlte_boost 6\nlte_range 600 1199\n')
        self.wait_signal(2,800)
        self.assertEqual(Path(str(self.path)+'.status').read_text().split()[5],'2')
        self.request(b'AT+CSQ\n');self.assertEqual(self.signal()['level'],2)
        self.request(b'AT+TESTEARFCN=5170\n');self.request(b'AT+CEREG?\n');self.wait_signal(1,5170)
        config.write_text('\n');self.wait_signal(3)

    def test_native_signal_measure_selection_and_unknown_fallback(self):
        self.request(b'AT+CEREG?\n')
        config=Path(str(self.path)+'.signal-conf');config.write_text('lte_params 7\n')
        self.request(b'AT+TESTSIGNAL=99,90,19,200\n');self.wait_signal(1)
        config.write_text('lte_params 7\nlte_rsrp_only 1\n');self.wait_signal(4)
        config.write_text('lte_params 1\n')
        self.request(b'AT+TESTSIGNAL=7,2147483647,2147483647,2147483647\n');self.wait_signal(2)

    def test_incoming_call_is_approved_for_alerting_without_answering(self):
        self.request(b"AT+TESTINCOMING\n")
        self.request(b"AT+CLCC\n")
        snapshot = Path(str(self.path) + ".calls").read_text()
        self.assertIn('+FLIPCALL: 4,1,1,"123"', snapshot)
        events = Path(str(self.path) + ".events").read_text()
        self.assertIn("TEST incoming permission accepted", events)
        self.assertIn("+FLIPINCOMING: approved", events)

    def test_an_emergency_number_is_marked_before_its_call_records(self):
        """+FLIPCALLECC: <index> right before the call's identity record, so the call log can leave it out (stock
        CallLogManager); a number off the emergency list is never marked."""
        events = Path(str(self.path) + ".events")
        self.request(b"AT+TESTINCOMING\n"); self.request(b"AT+CLCC\n")
        self.assertNotIn("+FLIPCALLECC", events.read_text())
        self.restart(FLIP_TEST_ECCLIST="123")
        self.request(b"AT+TESTINCOMING\n"); self.request(b"AT+CLCC\n")
        lines = [line.split(" ", 1)[1] for line in events.read_text().splitlines() if " " in line]
        marked = [i for i, line in enumerate(lines) if line == "+FLIPCALLECC: 1"]
        self.assertTrue(marked, lines[-6:])
        self.assertTrue(lines[marked[-1] + 1].startswith("+FLIPCALLID: 1,"))
        self.assertTrue(lines[marked[-1] + 2].startswith("+FLIPCALL: "))

    def test_malformed_incoming_permission_is_not_submitted(self):
        self.request(b"AT+TESTBADINCOMING\n")
        events = Path(str(self.path) + ".events").read_text()
        self.assertIn("ERROR malformed incoming call indication", events)
        self.assertNotIn("TEST incoming permission accepted", events)

    def test_call_snapshot_handles_ims_voice_and_hangup(self):
        self.request(b"ATD123;\n")
        self.request(b"AT+CLCC\n")
        path = Path(str(self.path) + ".calls")
        self.assertEqual(path.read_text(), f'{self.process.pid}\n+FLIPCALL: 2,0,1,"123"\n')
        self.request(b"ATH\n")
        self.request(b"AT+CLCC\n")
        self.assertEqual(path.read_text(), f"{self.process.pid}\n+FLIPCALL: idle\n")

    def test_shutdown_uses_stock_typed_order_and_blocks_reopening_radio(self):
        self.assertEqual(self.request(b"AT+FLIPSHUTDOWN\n"), b"OK\n")
        events = Path(str(self.path) + ".events").read_text()
        first=events.index("TEST shutdown request 2082")
        power=events.index("TEST shutdown request 23", first)
        off=events.index("TEST shutdown request 129", power)
        self.assertLess(first,power);self.assertLess(power,off)
        self.assertIn("TEST radio power args 0,0,0", events[power:off])
        self.assertIn("+FLIPIMS: deregistration complete",events)
        self.assertTrue((Path(self.directory.name)/"shutting-down").exists())
        self.assertIn(b"shutting down",self.request(b"AT+CSQ\n"))
        self.assertEqual(self.request(b"AT+FLIPSHUTDOWN\n"),b"OK\n")

    def shutdown_mode(self, mode):
        self.process.terminate(); self.process.wait(timeout=5)
        self.path.unlink(missing_ok=True)
        self.env['FLIP_TEST_SHUTDOWN'] = mode
        self.process = subprocess.Popen([self.binary], env=self.env)
        deadline = time.monotonic()+3
        while not self.path.exists():
            self.assertIsNone(self.process.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def test_radio_timeout_still_submits_final_modem_poweroff(self):
        self.shutdown_mode('radio-timeout')
        start = time.monotonic()
        self.assertIn(b'incomplete', self.request(b'AT+FLIPSHUTDOWN\n'))
        self.assertLess(time.monotonic()-start, 1)
        self.assertIn('TEST shutdown request 129', Path(str(self.path)+'.events').read_text())

    def test_deregistration_timeout_cannot_block_modem_poweroff(self):
        self.shutdown_mode('dereg-timeout')
        self.assertEqual(self.request(b'AT+FLIPSHUTDOWN\n'), b'OK\n')
        events = Path(str(self.path)+'.events').read_text()
        self.assertIn('TEST shutdown request 129', events)
        self.assertIn('dereg=110 radio=0 modem=0', events)

    def test_missing_deregistration_event_is_bounded(self):
        self.shutdown_mode('no-dereg-event')
        start = time.monotonic()
        self.assertEqual(self.request(b'AT+FLIPSHUTDOWN\n'), b'OK\n')
        self.assertLess(time.monotonic()-start, 1)

    def test_deregistration_completes_when_the_request_is_answered(self):
        """The modem answers AT+EIMSDEREG=1 after IMS has deregistered; the completion URC 3052 never comes on this
        firmware (docs/telephony/radio-shutdown.md). No event: the answer alone ends the stage, without the bound."""
        self.shutdown_mode('no-dereg-event')
        start = time.monotonic()
        self.assertEqual(self.request(b'AT+FLIPSHUTDOWN\n'), b'OK\n')
        self.assertLess(time.monotonic()-start, .4)
        events = Path(str(self.path)+'.events').read_text()
        self.assertIn('dereg=0 radio=0 modem=0', events)
        self.assertLess(events.index('TEST shutdown request 2082'), events.index('+FLIPIMS: deregistration complete'))
        self.assertLess(events.index('+FLIPIMS: deregistration complete'), events.index('TEST shutdown request 23'))

    def test_concurrent_shutdown_clients_share_one_sequence(self):
        self.shutdown_mode('no-dereg-event')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.request, [b'AT+FLIPSHUTDOWN\n']*2))
        self.assertEqual(results, [b'OK\n', b'OK\n'])
        self.assertEqual(Path(str(self.path)+'.events').read_text().count('TEST shutdown request 129'), 1)

    def test_disconnected_shutdown_client_does_not_cancel_poweroff(self):
        self.shutdown_mode('no-dereg-event')
        with self.connect() as client:
            client.sendall(b'AT+FLIPSHUTDOWN\n'); client.shutdown(socket.SHUT_WR)
        time.sleep(.02)
        self.assertEqual(self.request(b'AT+FLIPSHUTDOWN\n'), b'OK\n')
        self.assertEqual(Path(str(self.path)+'.events').read_text().count('TEST shutdown request 129'), 1)

    def test_shutdown_failure_is_reported_and_not_retried(self):
        self.shutdown_mode('modem-error')
        self.assertIn(b'incomplete', self.request(b'AT+FLIPSHUTDOWN\n'))
        self.assertIn(b'incomplete', self.request(b'AT+FLIPSHUTDOWN\n'))
        self.assertEqual(Path(str(self.path)+'.events').read_text().count('TEST shutdown request 129'), 1)

    def test_unresponsive_modem_has_one_total_shutdown_deadline(self):
        self.shutdown_mode('no-replies')
        start = time.monotonic()
        self.assertIn(b'incomplete', self.request(b'AT+FLIPSHUTDOWN\n'))
        self.assertLess(time.monotonic()-start, 1.6)
        self.assertIn('TEST shutdown request 129', Path(str(self.path)+'.events').read_text())

    def test_boot_orders_power_data_and_sms_without_fixed_sleeps(self):
        self.env['FLIP_TEST_BOOT_SEQUENCE'] = 'ready'
        start = time.monotonic(); self.shutdown_mode('none')
        self.assertLess(time.monotonic()-start, .4)
        events = Path(str(self.path)+'.events').read_text()
        self.assertLess(events.index('TEST boot radio power'), events.index('TEST boot data allow'))
        self.assertLess(events.index('TEST boot data allow'), events.index('TEST boot SMS ready'))
        self.assertIn("TEST radio power args 1,0,0", events)

    def test_boot_wakes_on_transport_availability(self):
        self.env['FLIP_TEST_BOOT_SEQUENCE'] = 'delayed'
        start = time.monotonic(); self.shutdown_mode('none')
        elapsed = time.monotonic()-start
        self.assertGreater(elapsed, .07)
        self.assertLess(elapsed, .5)
        self.assertIn(b'OK', self.request(b'AT+CPIN?\n'))

    def test_failed_boot_does_not_allow_data(self):
        self.process.terminate(); self.process.wait(timeout=5)
        self.env['FLIP_TEST_BOOT_SEQUENCE'] = 'unavailable'
        start = time.monotonic()
        failed = subprocess.run([self.binary], env=self.env, timeout=2)
        self.assertEqual(failed.returncode, 1)
        self.assertLess(time.monotonic()-start, 1)
        self.assertNotIn('TEST boot data allow', Path(str(self.path)+'.events').read_text())

    def test_native_sms_request_preserves_pdu_and_reports_reference(self):
        pdu = "0021000A91214365870900000AE8329BFD4697D9EC37"
        command = f'AT+CMGS={len(bytes.fromhex(pdu))-1},"{pdu}"\n'
        self.assertEqual(self.request(command.encode()), b"+CMGS: 73\nOK\n")
        self.assertEqual(self.request(b'AT+CMGS=1,"00"\n'), b"ERROR invalid SMS PDU\n")

    def test_native_data_setup_list_and_release(self):
        values = ["16", "0", "example.invalid", "", "", "0", "IPV4V6", "IPV4V6",
                  "130", "0", "0", "0", "", "", "0", "1"]
        Path(str(self.path) + ".data-mms.args").write_text("\n".join(values) + "\n")
        reply = self.request(b"AT+FLIPDATA=mms\n")
        self.assertTrue(reply.endswith(b"OK\n"))
        result = json.loads(reply.splitlines()[0])[0]
        self.assertEqual((result["cid"], result["interface"], result["active"]), (3, "ccmni7", 2))
        self.assertEqual(json.loads(self.request(b"AT+FLIPDATALIST\n").splitlines()[0])[0]["cid"], 3)
        self.assertEqual(self.request(b"AT+FLIPDATAOFF=1210\n"), b"OK\n")
        self.assertEqual(self.request(b"AT+FLIPDATALIST\n"), b"[]\nOK\n")

    def test_tethering_context_uses_its_own_profile_file(self):
        values = ["16", "1", "tether.example.invalid", "", "", "0", "IPV4V6", "IPV4V6",
                  "8", "0", "1", "0", "", "", "0", "1"]
        self.assertIn(b"ERROR data profile unavailable", self.request(b"AT+FLIPDATA=dun\n"))
        Path(str(self.path) + ".data-dun.args").write_text("\n".join(values) + "\n")
        self.assertTrue(self.request(b"AT+FLIPDATA=dun\n").endswith(b"OK\n"))
        self.assertIn(b"ERROR invalid profile", self.request(b"AT+FLIPDATA=ims\n"))

    def reconcile_starts(self):
        events = Path(str(self.path) + ".events")
        return events.read_bytes().count(b"TEST data reconcile started") if events.exists() else 0

    def test_context_list_changes_reach_the_state_owner_once_at_a_time(self):
        self.request(b"AT+TESTBEARER=1\n")
        time.sleep(.2)
        self.assertEqual(self.reconcile_starts(), 0)              # nothing published: nothing to reconcile
        gate = Path(self.directory.name) / "reconcile-running"
        gate.touch()
        self.restart(FLIP_TEST_RECONCILE_GATE=str(gate))
        Path(str(self.path) + ".data-dun.json").write_text("{}")
        self.request(b"AT+TESTBEARER=0\n")
        deadline = time.monotonic() + 5
        while self.reconcile_starts() < 1 and time.monotonic() < deadline: time.sleep(.01)
        for _ in range(3):                                        # changes while it runs
            self.request(b"AT+TESTBEARER=1\n")
        time.sleep(.2)
        self.assertEqual(self.reconcile_starts(), 1)
        gate.unlink()                                             # the run ends: exactly one more
        deadline = time.monotonic() + 5
        while self.reconcile_starts() < 2 and time.monotonic() < deadline: time.sleep(.01)
        time.sleep(.3)
        self.assertEqual(self.reconcile_starts(), 2)
        self.request(b"AT+TESTBEARER=0\n")
        deadline = time.monotonic() + 5
        while self.reconcile_starts() < 3 and time.monotonic() < deadline: time.sleep(.01)
        self.assertEqual(self.reconcile_starts(), 3)              # and the next change is seen again

    def test_data_profile_errors_do_not_touch_modem(self):
        self.assertIn(b"ERROR invalid profile", self.request(b"AT+FLIPDATA=../other\n"))
        self.assertIn(b"ERROR data profile unavailable", self.request(b"AT+FLIPDATA=mms\n"))
        self.assertIn(b"ERROR invalid data context", self.request(b"AT+FLIPDATAOFF=3;ATD123\n"))

    def test_data_settings_use_stock_typed_request_and_complete_payload(self):
        self.assertEqual(self.request(b'AT+FLIPDATASETTINGS=?\n'),b'[{"version":1}]\nOK\n')
        for values in ('1,0,0','0,1,-2'):
            self.assertEqual(self.request(('AT+FLIPDATASETTINGS='+values+'\n').encode()),b'OK\n')
        events=Path(str(self.path)+'.events').read_text()
        self.assertIn('TEST data settings 1 0 0',events)
        self.assertIn('TEST data settings 0 1 -2',events)

    def test_invalid_data_settings_never_reach_ril(self):
        for value in ('','1','1,0','1,0,1','1,0,-1','1,0,0,1','2,0,0','1,2,0','4294967297,0,0','1,0,0;ATD123'):
            with self.subTest(value=value):
                self.assertEqual(self.request(('AT+FLIPDATASETTINGS='+value+'\n').encode()),b'ERROR invalid data settings\n')
        self.assertNotIn('TEST data settings',Path(str(self.path)+'.events').read_text())

    def test_modem_retry_reset_uses_stocks_typed_request(self):
        # MtkRIL.resetMdDataRetryCount -> RFX 53015 with the APN string (raw AT+EDRETRY is refused by the vendor)
        self.assertEqual(self.request(b'AT+FLIPDATARESET="VZWINTERNET"\n'), b'OK\n')
        self.assertIn('TEST data retry reset VZWINTERNET', Path(str(self.path)+'.events').read_text())
        for value in ('', '""', 'VZWINTERNET', '"a"b"', '"a b"', '"a\\b"', '"' + 'x' * 100 + '"', '"x";ATD1'):
            with self.subTest(value=value):
                self.assertEqual(self.request(('AT+FLIPDATARESET=' + value + '\n').encode()), b'ERROR invalid APN\n')
        self.assertEqual(Path(str(self.path)+'.events').read_text().count('TEST data retry reset'), 1)
        self.restart(FLIP_TEST_RETRY_RESET_FAIL='1')
        self.assertEqual(self.request(b'AT+FLIPDATARESET="VZWINTERNET"\n'), b'ERROR RIL 2\n')

    def test_the_modems_retry_reset_indication_is_published(self):
        marker = Path(str(self.path) + '.data-retry-reset')
        # made at start (generation 0), so flip-mobiled watches the file itself, never /run (handset A9)
        self.assertEqual(marker.read_text(), '0\n')
        self.request(b'AT+TESTRETRYRESET\n')
        deadline = time.monotonic() + 3
        while marker.read_text() != '1\n' and time.monotonic() < deadline: time.sleep(.01)
        self.assertEqual(marker.read_text(), '1\n')
        self.request(b'AT+TESTRETRYRESET\n')
        deadline = time.monotonic() + 3
        while marker.read_text() != '2\n' and time.monotonic() < deadline: time.sleep(.01)
        self.assertEqual(marker.read_text(), '2\n')
        self.assertIn('modem data retry count reset', Path(str(self.path)+'.events').read_text())
        self.restart()                                                   # an adapter restart keeps the marker
        self.assertEqual(marker.read_text(), '2\n')

    def test_failed_typed_data_settings_are_not_success(self):
        self.restart(FLIP_TEST_DATA_SETTINGS_FAIL='1')
        self.assertEqual(self.request(b'AT+FLIPDATASETTINGS=1,0,0\n'),b'ERROR RIL 2\n')

    def ia_file(self, values):
        path=Path(str(self.path)+'.ia.args')
        path.write_text('\n'.join(values)+'\n');path.chmod(0o600)
        return path

    def test_initial_attach_uses_six_stock_fields_and_zero_tail(self):
        self.assertEqual(self.request(b'AT+FLIPIA=?\n'),b'+FLIPIA: 1\nOK\n')
        self.ia_file(['fixture.invalid','IPV4V6','IP','2','fixture-user','private-test-password'])
        self.assertEqual(self.request(b'AT+FLIPIA\n'),b'OK\n')
        events=Path(str(self.path)+'.events').read_text()
        self.assertIn('TEST initial attach apn fixture.invalid protocol IPV4V6/IP auth 2 user-bytes 12 password-bytes 21 tail-zero',events)
        self.assertNotIn('fixture-user',events);self.assertNotIn('private-test-password',events)
        self.ia_file(['','IP','IPV6','0','',''])
        self.assertEqual(self.request(b'AT+FLIPIA\n'),b'OK\n')
        self.assertIn('apn  protocol IP/IPV6 auth 0',Path(str(self.path)+'.events').read_text())

    def test_bad_initial_attach_never_reaches_native_request(self):
        path=self.ia_file(['fixture.invalid','IPV4V6','IP','2','',''])
        valid=path.read_bytes()
        cases=[b'',valid[:-1],valid+b'extra\n',valid.replace(b'fixture.invalid',b'x'*256),
               valid.replace(b'fixture.invalid',b'x\0y'),valid.replace(b'IPV4V6',b'PPP'),
               valid.replace(b'IP\n',b'\n'),valid.replace(b'2\n',b'-1\n'),
               valid.replace(b'2\n',b'4294967298\n'),valid.replace(b'2\n',b'+2\n')]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                path.write_bytes(raw)
                self.assertEqual(self.request(b'AT+FLIPIA\n'),b'ERROR invalid initial attach profile\n')
        self.assertNotIn('TEST initial attach',Path(str(self.path)+'.events').read_text())

    def test_initial_attach_file_is_private_regular_and_not_a_link(self):
        self.assertIn(b'ERROR',self.request(b'AT+FLIPIA\n'))
        path=self.ia_file(['fixture.invalid','IP','IP','0','',''])
        path.chmod(0o644)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPIA\n'))
        path.chmod(0o600);target=path.with_suffix('.target');path.rename(target);path.symlink_to(target)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPIA\n'))
        path.unlink();os.mkfifo(path,0o600)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPIA\n'))
        path.unlink();path.mkdir()
        self.assertIn(b'ERROR',self.request(b'AT+FLIPIA\n'))
        self.assertNotIn('TEST initial attach',Path(str(self.path)+'.events').read_text())

    def test_initial_attach_rejection_is_not_success(self):
        self.restart(FLIP_TEST_IA_FAIL='1')
        self.ia_file(['fixture.invalid','IP','IP','0','',''])
        self.assertEqual(self.request(b'AT+FLIPIA\n'),b'ERROR RIL 2\n')

    def profile_file(self, rows):
        path=Path(str(self.path)+'.profiles.args')
        path.write_text(str(len(rows))+'\n'+'\n'.join(v for row in rows for v in row)+'\n')
        path.chmod(0o600)
        return path

    def test_typed_profiles_follow_stock_pointer_array_and_field_order(self):
        # Distinct nonzero values catch the swapped fields that an all-zero
        # profile would hide. A second row catches pointer/contiguous confusion.
        row=['3','fixture.invalid','IPV4V6','IP','2','user','private-test-password',
             '1','31','7','9','1','17','4096','1428','gid','AB','15']
        self.profile_file([row,['0','ims','IPV6','IPV6','0','','','0','0','0','0','1','64','0','0','','','0']])
        self.assertEqual(self.request(b'AT+FLIPPROFILES\n'),b'OK\n')
        events=Path(str(self.path)+'.events').read_text()
        self.assertIn('TEST profiles 0 id 3 apn fixture.invalid protocol IPV4V6/IP auth 2 type 1 limits 31/7/9 enabled 1 masks 17/4096 mtu 1428 mvno gid/AB timer 15',events)
        self.assertIn('TEST profiles 1 id 0 apn ims protocol IPV6/IPV6',events)
        self.assertNotIn('private-test-password',events)

    def test_malformed_profile_batch_is_rejected_before_any_ril_request(self):
        row=['0','fixture.invalid','IP','IP','0','','','0','0','0','0','1','17','0','0','','','0']
        path=self.profile_file([row])
        valid=path.read_bytes()
        cases=[b'0\n',b'1025\n',valid[:-1],valid+b'junk\n',valid.replace(b'fixture.invalid',b'bad\0name'),
               valid.replace(b'fixture.invalid',b'x'*256),valid.replace(b'17\n',b'4294967296\n'),
               valid.replace(b'17\n',b'+17\n'),valid.replace(b'IP\n',b'PPP\n')]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                path.write_bytes(raw)
                self.assertEqual(self.request(b'AT+FLIPPROFILES\n'),b'ERROR invalid data profiles\n')
        # An invalid later row must not partially publish the first one.
        self.profile_file([row,[*row[:4],'99',*row[5:]]])
        self.assertIn(b'ERROR',self.request(b'AT+FLIPPROFILES\n'))
        self.assertNotIn('TEST profiles',Path(str(self.path)+'.events').read_text())

    def test_network_provided_empty_apn_and_unsigned_bearer_are_preserved(self):
        self.assertEqual(self.request(b'AT+FLIPPROFILES=?\n'),b'+FLIPPROFILES: 1\nOK\n')
        self.profile_file([['0','','IPV4V6','IPV4V6','0','','','0','0','0','0','1','21','4294967295','0','','','0']])
        self.assertEqual(self.request(b'AT+FLIPPROFILES\n'),b'OK\n')
        self.assertIn('apn  protocol IPV4V6/IPV4V6',Path(str(self.path)+'.events').read_text())

    def test_profile_store_requires_private_owned_regular_file(self):
        row=['0','fixture.invalid','IP','IP','0','','','0','0','0','0','1','17','0','0','','','0']
        path=self.profile_file([row]);path.chmod(0o644)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPPROFILES\n'))
        path.chmod(0o600);target=path.with_suffix('.target');path.rename(target);path.symlink_to(target)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPPROFILES\n'))
        path.unlink();os.mkfifo(path,0o600)
        self.assertIn(b'ERROR',self.request(b'AT+FLIPPROFILES\n'))
        self.assertNotIn('TEST profiles',Path(str(self.path)+'.events').read_text())

    def test_network_state_changed_is_acknowledged_with_the_operator_request(self):
        """The vendor library repeats "network state changed" every 3 s until RIL_REQUEST_OPERATOR arrives, which
        stock's poll always sends (libmtk-ril.so onHandleRetryNotifySystem; the fake library does the same every
        100 ms). One notification must cost one poll: without the acknowledgement the phone polled its modem every
        3 s around the clock."""
        counts = lambda: json.loads(self.request(b"AT+TESTRILCOUNTS\n").split(b"\n")[0])
        before = counts()
        self.assertTrue(self.request(b"AT+TESTNETSTATE=1,7\n").endswith(b"OK\n"))
        time.sleep(0.7)                                        # seven of the fake library's retry periods
        after = counts()
        self.assertEqual(after["r22"] - before["r22"], 1)      # acknowledged once
        self.assertEqual(after["retries"] - before["retries"], 0)   # and the library never had to repeat itself
        self.assertLessEqual(after["r21"] - before["r21"], 1)  # one data registration poll at most
        self.assertTrue(self.request(b"AT+TESTNETSTATE=1,7\n").endswith(b"OK\n"))   # a second change: one more, not more
        time.sleep(0.4)
        self.assertEqual(counts()["r22"] - before["r22"], 2)
        self.assertEqual(counts()["retries"] - before["retries"], 0)

    def test_typed_profile_ril_rejection_is_not_acknowledged_as_success(self):
        self.restart(FLIP_TEST_PROFILES_FAIL='1')
        self.profile_file([['0','fixture.invalid','IP','IP','0','','','0','0','0','0','1','17','0','0','','','0']])
        self.assertEqual(self.request(b'AT+FLIPPROFILES\n'),b'ERROR RIL 2\n')

    def test_failed_persistence_must_not_ack_success(self):
        (Path(self.directory.name) / "inbox").rmdir()
        (Path(self.directory.name) / "inbox").write_text("not a directory")
        self.assertIn(b"OK", self.request(b"AT+TESTSMS\n"))
        events = Path(str(self.path) + ".events").read_text()
        self.assertIn("TEST SMS ACK rejected", events)
        self.assertNotIn("TEST SMS ACK accepted", events)


if __name__ == "__main__":
    unittest.main()
