"""Outgoing ringback end to end on the host: the real radio adapter (flip-rild, fake RIL), the real call-audio owner
(flip-call-event, run after every radio change as the adapter runs it on the phone), the real client
(flip-audio-native) and the real audio daemon (flip-audiod, fake stock HAL that records every buffer per device).
Synthetic calls and audio only; nothing is audible and nothing touches a phone or a network.

    FLIP_TEST_ROOT=<tree> python3 -B tools/ux/ringback/test_ringback.py [-k name]

Tones are checked by Goertzel power at the stock frequencies and by the on/off cadence of the recorded samples;
the fake HAL is paced 5x faster than real time (FLIP_AUDIO_TEST_WRITE_US=2000)."""
from contextlib import redirect_stderr
import io
import json
import math
import os
from pathlib import Path
import runpy
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or Path(__file__).resolve().parents[3])
LOCAL = ROOT / "build/rootfs-overlay/usr/local"
RADIO_SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
                 "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]
RATE = 48000
PACE_US = 2000              # one 10 ms buffer every 2 ms: 5x real time
SPEED = 10000 / PACE_US

# Stock libaudioclient TONE_SUP_RINGTONE per region (DESIGN.md section 2): frequencies, cadence (on, off, ...).
ANSI = ((440, 480), (2000, 4000))
CEPT = ((425,), (1000, 4000))
DOUBLE = lambda f, last=2000: (f, (400, 200, 400, last))
TONES = {"311": ANSI, "302": ANSI, "440": CEPT, "234": DOUBLE((400, 450)), "505": DOUBLE((400, 450)),
         "525": DOUBLE((401, 425, 449)), "454": DOUBLE((440, 480), 3000), "272": DOUBLE((400, 450)),
         "404": DOUBLE((375, 400, 425)), "262": CEPT, "0": CEPT}
PROBES = (350, 375, 400, 425, 440, 450, 480, 620, 1000)


def goertzel(samples, frequency):
    k = 2 * math.cos(2 * math.pi * frequency / RATE)
    s1 = s2 = 0.0
    for x in samples:
        s1, s2 = x + k * s1 - s2, s1
    return s1 * s1 + s2 * s2 - k * s1 * s2


def left(data):
    count = len(data) // 4
    return list(struct.unpack(f"<{count * 2}h", data[:count * 4]))[0::2]


def runs(samples, block=480):
    """[(on, ms), ...] of the recording, in 10 ms blocks."""
    result = []
    for start in range(0, len(samples) - block + 1, block):
        on = max(abs(x) for x in samples[start:start + block]) > 200
        if result and result[-1][0] == on:
            result[-1][1] += 10
        else:
            result.append([on, 10])
    return [tuple(r) for r in result]


class Ringback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="ringback-build-", dir=os.environ.get("TMPDIR"))
        build = Path(cls.build.name)
        cls.radio_binary, cls.audio_binary = build / "flip-rild", build / "flip-audiod"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", "-o",
                        str(cls.radio_binary), *[str(ROOT / s) for s in RADIO_SOURCES]], check=True)
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-O1", "-g", "-fsanitize=address,undefined",
                        "-fno-sanitize-recover=all", "-Wall", "-Wextra", "-Werror", "-pthread", "-o",
                        str(cls.audio_binary), str(ROOT / "build/tools/flip-audiod.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    # ---- fixture -------------------------------------------------------------------------------------------
    def setUp(self, mcc="311"):
        self.work = tempfile.TemporaryDirectory(prefix="ringback-", dir=os.environ.get("TMPDIR"))
        self.root = root = Path(self.work.name)
        self.device, self.pcm = root / "device", root / "pcm"
        self.device.mkdir(); self.pcm.mkdir()
        self.radio_socket, self.audio_socket = root / "radio.sock", root / "audio.sock"
        self.hal, self.faults_file, self.quiet_marker = root / "hal.log", root / "faults", root / "quiet"
        self.standby_log = root / "standby"
        self.jack_fifo = root / "jack"; os.mkfifo(self.jack_fifo)     # the wired jack's switch events
        self.radio = None
        self.start_radio(mcc)
        self.audio_env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.audio_socket), FLIP_DEVICE_DIR=str(self.device),
                              FLIP_AUDIO_TEST_HAL=str(self.hal), FLIP_AUDIO_TEST_FAIL=str(self.faults_file),
                              FLIP_AUDIO_QUIET=str(self.quiet_marker), FLIP_AUDIO_VOLUME_CONFIG=str(root / "volume"),
                              FLIP_AUDIO_TEST_PCM_DIR=str(self.pcm), FLIP_AUDIO_TEST_WRITE_US=str(PACE_US),
                              FLIP_AUDIO_TEST_STANDBY=str(self.standby_log),
                              FLIP_AUDIO_TEST_SILENCED=str(root / "silenced"),
                              FLIP_AUDIO_TEST_JACK=str(self.jack_fifo),
                              ASAN_OPTIONS="detect_leaks=0:abort_on_error=1", UBSAN_OPTIONS="halt_on_error=1")
        self.start_audio()
        # The real client, pointed at this daemon.
        self.client = root / "flip-audio-native"
        text = (LOCAL / "sbin/flip-audio-native").read_text()
        if 'os.environ.get("FLIP_AUDIO_SOCK")' not in text:       # an older client has a fixed path
            self.assertTrue('SOCKET = "/run/flip-audio.sock"' in text, "unknown flip-audio-native")
            text = text.replace('SOCKET = "/run/flip-audio.sock"', f'SOCKET = "{self.audio_socket}"')
        self.client.write_text(text)
        self.files = {"/run/flip-modem.sock.calls": Path(str(self.radio_socket) + ".calls"),
                      "/run/flip-device/ringback": self.device / "ringback",
                      "/run/flip-device/serving-mcc": self.device / "serving-mcc",
                      "/etc/flip/carrier.json": root / "carrier.json",
                      "/run/flip-ui/call-silenced": root / "silenced",
                      "/etc/flip/call_sound": root / "call_sound",
                      "/run/lock/flip-call-audio.lock": root / "call-audio.lock"}
        saved = list(sys.path)
        sys.path.insert(0, str(LOCAL / "lib/flip"))
        try:
            self.owner_globals = runpy.run_path(str(LOCAL / "sbin/flip-call-event"))
        finally:
            sys.path[:] = saved
        self.owner_globals["main"].__globals__.update(Path=self.mapped, open=self.mapped_open, audio=self.audio,
                                                      CallStore=self.no_history, process_exists=self.alive)
        self.owner_errors = []

    def tearDown(self):
        for process in (self.radio, self.audio_process):
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
        if self.audio_process.returncode not in (0, -signal.SIGKILL, None):
            self.fail(f"audio daemon ended with {self.audio_process.returncode}")
        self.work.cleanup()

    def start_radio(self, mcc):
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.radio_socket), FLIP_SMS_INBOX=str(self.root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(self.root / "shutting-down"), FLIP_DEVICE_DIR=str(self.device),
                   FLIP_USSD_FILE=str(self.root / "ussd"))
        env["FLIP_TEST_MCC"] = mcc
        self.radio = subprocess.Popen([self.radio_binary], env=env)
        deadline = time.monotonic() + 5
        while not self.radio_socket.exists() or not Path(str(self.radio_socket) + ".calls").exists():
            self.assertIsNone(self.radio.poll()); self.assertLess(time.monotonic(), deadline); time.sleep(.01)
        if mcc != "0":
            while not (self.device / "serving-mcc").exists() and time.monotonic() < deadline:
                time.sleep(.01)

    def start_audio(self):
        self.audio_socket.unlink(missing_ok=True)
        self.audio_process = subprocess.Popen([self.audio_binary], env=self.audio_env)
        deadline = time.monotonic() + 5
        while not self.audio_socket.exists():
            self.assertIsNone(self.audio_process.poll()); self.assertLess(time.monotonic(), deadline); time.sleep(.01)

    def mapped(self, name, *rest):
        return Path(self.files.get(str(name), name), *rest)

    def mapped_open(self, name, mode):
        return open(self.files[name], mode)

    def audio(self, *args):
        result = subprocess.run([sys.executable, "-I", "-B", str(self.client), *args], text=True,
                                capture_output=True, timeout=70,
                                env=dict(os.environ, FLIP_AUDIO_SOCK=str(self.audio_socket)))
        self.trace.append((args, result.returncode, result.stdout))
        return result

    def alive(self, name):
        """The owner's process check, answered for this test's own processes (a host-wide pgrep would see other
        test runs)."""
        process = {"flip-rild": self.radio, "flip-audiod": self.audio_process}[name]
        return process.poll() is None

    def no_history(self):
        class Nothing:
            def sync(self): pass
            def close(self): pass
        return Nothing()

    trace = []

    # ---- stimuli: the owner runs exactly as often as flip-rild starts it (its host build logs each start) -----
    def at(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(str(self.radio_socket))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def owner(self):
        self.trace = []
        output = io.StringIO()
        with redirect_stderr(output):
            self.owner_globals["main"]()
        if output.getvalue():
            self.owner_errors.append(output.getvalue())
        return output.getvalue()

    def owner_runs(self, stimulus):
        events = Path(str(self.radio_socket) + ".events")
        before = events.read_text().count("TEST call owner run") if events.exists() else 0
        stimulus()
        output = ""
        for _ in range(events.read_text().count("TEST call owner run") - before):
            output += self.owner()
        return output

    def calls(self, spec):
        """spec like "1:3" or "1:1,2:3" (index:state, +CLCC states), "" for no call."""
        self.assertIn("OK", self.at(f"AT+TESTCALLS={spec}"))
        return self.owner_runs(lambda: self.at("AT+CLCC"))

    def network(self, active):
        return self.owner_runs(lambda: self.at(f"AT+TESTRINGBACK={int(active)}"))

    def dial_to_alerting(self, index=1, held=""):
        prefix = f"{held}," if held else ""
        self.calls(f"{prefix}{index}:2")                      # dialing: speech opens (flip-call does it first)
        self.assertFalse(self.ringback_on(), "no tone before the network asks for it")
        self.calls(f"{prefix}{index}:3")                      # alerting
        self.assertFalse(self.ringback_on(), "alerting alone is not a request")
        self.network(1)                                       # +ECPI 2, in-band 0 -> URC 1029 = 1

    # ---- observations ---------------------------------------------------------------------------------------
    def request(self, command):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(str(self.audio_socket))
            s.sendall(command.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def status(self):
        return self.request("status")

    def jack(self, *switches):
        """The jack reports these switches (SW_HEADPHONE_INSERT 2, SW_MICROPHONE_INSERT 4) in one SYN_REPORT."""
        def event(kind, code, value):
            return struct.pack("@qqHHi", 0, 0, kind, code, value)
        records = b"".join(event(5, code, int(code in switches)) for code in (2, 4)) + event(0, 0, 0)
        fd = os.open(self.jack_fifo, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, records)
        finally:
            os.close(fd)

    def wait_status(self, text):
        deadline = time.monotonic() + 5
        while text not in self.status():
            self.assertLess(time.monotonic(), deadline, f"never {text}: {self.status()}")
            time.sleep(.01)

    def ringback_on(self):
        return "ringback=1" in self.status()

    def size(self, device):
        path = self.pcm / f"{device}.pcm"
        return path.stat().st_size if path.exists() else 0

    def assertGrows(self, device):
        first = self.size(device); time.sleep(.15)
        self.assertGreater(self.size(device), first, f"nothing is written to device {device}")

    def assertSilent(self, *devices):
        devices = devices or (0, 1, 2, 4, 8)
        first = {d: self.size(d) for d in devices}
        time.sleep(.2)
        self.assertEqual({d: self.size(d) for d in devices}, first, "something is still being written")

    def assertNoWriteAfterClose(self):
        self.assertFalse((self.pcm / "0.pcm").exists(), "a buffer was written to a closed stream")

    def samples(self, device, skip_ms=0, ms=None):
        data = (self.pcm / f"{device}.pcm").read_bytes()
        start = skip_ms * RATE // 1000 * 4
        end = None if ms is None else start + ms * RATE // 1000 * 4
        return left(data[start:end])

    def assertTone(self, samples, frequencies):
        power = {f: goertzel(samples, f) for f in sorted(set(PROBES) | set(frequencies))}
        top = max(power.values())
        self.assertGreater(top, 0, "silence")
        for f in frequencies:
            self.assertGreater(power[f], top * .1, f"{f} Hz missing: {power}")
        for f, p in power.items():
            if all(abs(f - g) > 3 for g in frequencies):
                self.assertLess(p, top * .01, f"{f} Hz present: {power}")

    def assertCadence(self, device, tone, cycles=2):
        frequencies, cadence = tone
        period = sum(cadence)
        self.wait_for_audio(device, period * cycles + 50)
        recorded = runs(self.samples(device, ms=period * cycles))
        expected = []
        for _ in range(cycles):
            expected += [(i % 2 == 0, ms) for i, ms in enumerate(cadence)]
        self.assertEqual(recorded, expected)
        self.assertTone(self.samples(device, 0, min(cadence[0], 300)), frequencies)

    def wait_for_audio(self, device, ms):
        deadline = time.monotonic() + ms / 1000 / SPEED * 3 + 5
        while self.size(device) < ms * RATE // 1000 * 4:
            self.assertLess(time.monotonic(), deadline, f"device {device} got {self.size(device)} bytes")
            time.sleep(.02)

    def hal_lines(self):
        return self.hal.read_text().splitlines() if self.hal.exists() else []

    # ---- tests ----------------------------------------------------------------------------------------------
    def test_01_alerting_without_early_media_plays_the_stock_cadence_on_the_earpiece(self):
        self.dial_to_alerting()
        self.assertIn("call=1", self.status())
        self.assertTrue(self.ringback_on())
        self.assertCadence(1, ANSI)                           # serving network 311 (us): 440+480, 2 s / 4 s
        for device in (2, 4, 8):
            self.assertEqual(self.size(device), 0, "the tone is only on the call route")
        self.assertIn("open_stream 1", self.hal_lines())
        self.assertEqual(self.hal_lines().count("open_stream 1"), 1, "no stream of its own: the call's stream")
        self.assertEqual(self.owner_errors, [])

    def test_02_country_cadences_match_stock_for_every_region(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        for mcc, tone in TONES.items():
            with self.subTest(mcc=mcc):
                for path in self.pcm.iterdir():
                    path.unlink()
                self.assertEqual(self.request(f"ringback {mcc}"), "OK\n")
                self.assertCadence(1, tone, cycles=1)
                self.assertEqual(self.request("ringback-stop"), "OK\n")
        for bad in ("", "-1", "1000", "31a", " 311", "311 ", "3111"):
            self.assertEqual(self.request(f"ringback {bad}"), "ERROR invalid audio command\n", bad)

    def test_03_country_falls_back_from_the_network_to_the_sim_then_the_default(self):
        self.radio.terminate(); self.radio.wait(timeout=10)
        self.radio_socket.unlink(missing_ok=True)
        self.start_radio("0")                                   # no valid serving network: no serving country
        self.assertFalse((self.device / "serving-mcc").exists(), "a fresh backend has no serving country")
        (self.root / "carrier.json").write_text(json.dumps({"carrier": "x", "operator": "23410"}))
        self.dial_to_alerting()
        self.assertCadence(1, TONES["234"])                     # SIM country gb
        self.calls("")
        (self.root / "carrier.json").write_text("{not json")
        for path in self.pcm.iterdir():
            path.unlink()
        self.dial_to_alerting()
        self.assertCadence(1, CEPT)                             # nothing known: CEPT, as stock with no country
        self.assertIn(("ringback", "0"), [t[0] for t in self.trace])

    def test_04_early_media_stops_the_tone_and_keeps_the_call_audio(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.network(0)                                         # +ECPI 2/4/5 with in-band 1
        self.assertFalse(self.ringback_on())
        self.assertSilent()
        status = self.status()
        self.assertIn("call=1", status, "early media needs the speech path")
        self.assertTrue(self.standby_log.exists(), "the background sound is switched off")
        self.network(1)                                         # the network stops its audio again
        self.assertTrue(self.ringback_on())
        self.assertGrows(1)

    def test_05_far_end_answer_stops_the_tone(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.network(0); self.calls("1:0")                      # stock order: 1029 = 0 at +ECPI 6, then active
        self.assertFalse(self.ringback_on()); self.assertSilent()
        self.assertIn("call=1", self.status())

    def test_06_answer_without_a_stop_indication_still_stops_the_tone(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.calls("1:0")                                       # the call list alone
        self.assertEqual((self.device / "ringback").read_text(), "0\n")
        self.assertFalse(self.ringback_on()); self.assertSilent()
        self.network(1)                                         # a late request for a connected call
        self.assertFalse(self.ringback_on(), "only a call in setup gets the tone")
        self.at("AT+CLCC")                                      # the adapter's next call poll
        self.assertEqual((self.device / "ringback").read_text(), "0\n", "a stray request is not kept")

    def test_07_hang_up_ends_tone_and_speech_with_nothing_written_after_close(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.calls("")
        status = self.status()
        self.assertIn("call=0", status); self.assertIn("ringback=0", status)
        self.assertSilent(); self.assertNoWriteAfterClose()

    def test_08_far_end_busy_and_call_failure_stop_the_tone(self):
        self.dial_to_alerting()
        self.network(0)                                         # in-band busy announcement
        self.calls("")                                          # released
        self.assertIn("ringback=0", self.status()); self.assertSilent()
        self.dial_to_alerting()                                 # busy without any in-band audio
        self.assertGrows(1)
        self.calls("")
        self.assertIn("ringback=0", self.status()); self.assertSilent(); self.assertNoWriteAfterClose()
        self.calls("1:2")                                       # a dial that fails before alerting
        self.network(1)
        self.assertTrue(self.ringback_on(), "dialing counts as setup (Telecom DIALING)")
        self.calls("")
        self.assertIn("call=0", self.status()); self.assertSilent(); self.assertNoWriteAfterClose()

    def test_09_hold_and_resume_never_carry_the_tone_to_another_call(self):
        self.calls("1:0")                                       # call A connected
        self.calls("1:1")                                       # A on hold
        self.assertFalse(self.ringback_on())
        self.dial_to_alerting(2, held="1:1")                    # call B rings at the far end
        self.assertTrue(self.ringback_on()); self.assertGrows(1)
        self.calls("1:1")                                       # B ends; A stays held
        self.assertEqual((self.device / "ringback").read_text(), "0\n", "a held call does not keep the request")
        self.assertFalse(self.ringback_on()); self.assertSilent()
        self.calls("1:1,2:2")                                   # redial while A is held
        self.assertFalse(self.ringback_on(), "the next call does not inherit the old request")
        self.calls("1:1,2:3"); self.network(1)
        self.assertTrue(self.ringback_on())
        self.calls("1:1,2:0")                                   # B answered
        self.assertFalse(self.ringback_on())
        self.calls("1:0,2:1")                                   # swap: A resumed, B held
        self.assertFalse(self.ringback_on()); self.assertSilent()

    def test_10_redial_starts_again_only_on_the_new_request_and_from_the_cadence_start(self):
        self.dial_to_alerting()
        self.wait_for_audio(1, 2500)
        self.network(0); self.calls("")                         # busy, released
        for path in self.pcm.iterdir():
            path.unlink()
        self.calls("1:2"); self.calls("1:3")
        self.assertFalse(self.ringback_on())
        self.network(1)
        self.assertCadence(1, ANSI)                             # a fresh tone, from its first segment

    def test_11_speaker_mid_tone_moves_it_and_keeps_the_cadence(self):
        self.dial_to_alerting()
        self.wait_for_audio(1, 700)
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.assertTrue(self.ringback_on())
        before = self.size(1)
        self.assertGrows(2)
        self.assertEqual(self.size(1), before, "nothing more on the earpiece")
        self.wait_for_audio(2, 6000)
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertGrows(1)
        self.request("ringback-stop")
        joined = (self.pcm / "1.pcm").read_bytes()[:before] + (self.pcm / "2.pcm").read_bytes()
        cut = len(joined) // 4 * 4
        expected = [(i % 2 == 0, ms) for i, ms in enumerate(ANSI[1])]
        self.assertEqual(runs(left(joined[:cut]))[:2], expected, "the cadence continues across the route change")
        self.assertNoWriteAfterClose()
        self.assertEqual(self.owner_errors, [])

    def test_19_a_headset_plugged_mid_tone_takes_it_with_the_call_and_keeps_the_cadence(self):
        """The wired headset moves the call when the jack changes (stock CallAudioRouteStateMachine); the tone rides the call's
        stream, so it moves with it exactly as for Speaker: off the earpiece, onto the headset, cadence continuous;
        unplugged, back to the earpiece."""
        self.dial_to_alerting()
        self.wait_for_audio(1, 700)
        self.jack(4)                                              # a 4-pole headset: the microphone switch
        self.wait_status("call=4 ")
        self.assertTrue(self.ringback_on())
        before = self.size(1)
        self.assertGrows(4)
        self.assertEqual(self.size(1), before, "nothing more on the earpiece")
        self.wait_for_audio(4, 6000)
        self.jack()                                               # unplugged
        self.wait_status("call=1 ")
        self.assertGrows(1)
        self.request("ringback-stop")
        joined = (self.pcm / "1.pcm").read_bytes()[:before] + (self.pcm / "4.pcm").read_bytes()
        cut = len(joined) // 4 * 4
        expected = [(i % 2 == 0, ms) for i, ms in enumerate(ANSI[1])]
        self.assertEqual(runs(left(joined[:cut]))[:2], expected, "the cadence continues across the jack's move")
        self.assertNoWriteAfterClose()
        self.assertEqual(self.owner_errors, [])

    def test_12_headset_media_route_and_other_owners_never_touch_the_tone(self):
        self.dial_to_alerting()
        for command in ("route headphone", "ring-stop", "media-stop", "alert-stop", "stop", "volume 40",
                        "mute 1", "mute 0", "pause", "route receiver"):
            self.request(command)
            self.assertTrue(self.ringback_on(), command)
        self.assertGrows(1)
        self.assertEqual(self.size(8), 0, "never on the media route")
        self.assertIn("ERROR call in progress", self.request("play /nonexistent.wav"))
        self.assertIn("ERROR call in progress", self.request("ring"))
        self.assertTrue(self.ringback_on())

    def test_13_silent_ringer_settings_do_not_apply_and_quiet_keeps_it_off_the_loudspeaker(self):
        (self.root / "call_sound").write_text("0\n")             # ringtone off
        (self.root / "silenced").write_text("")                  # the last incoming ring was silenced
        self.dial_to_alerting()
        self.assertTrue(self.ringback_on(), "stock InCallTonePlayer checks no ringer mode")
        self.assertGrows(1)
        self.quiet_marker.write_text("")                         # quiet test mode
        self.assertEqual(self.request("call speaker"), "ERROR quiet mode\n")
        self.assertGrows(1); self.assertEqual(self.size(2), 0)
        self.calls(""); self.quiet_marker.unlink()
        self.calls("1:2")
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.quiet_marker.write_text("")
        self.calls("1:3"); self.network(1)
        self.assertFalse(self.ringback_on(), "nothing on the loudspeaker in quiet mode")
        self.assertIn(("ringback", "311"), [t[0] for t in self.trace])
        self.assertTrue(any(t[2].startswith("SKIPPED quiet") for t in self.trace))
        self.assertEqual(self.owner_errors, [], "a skipped tone is not an error")
        self.assertEqual(self.size(2), 0)

    def test_14_hal_failure_ends_only_the_tone_and_is_reported(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.faults_file.write_text("write_stream\n")
        deadline = time.monotonic() + 5
        while self.ringback_on():
            self.assertLess(time.monotonic(), deadline); time.sleep(.02)
        self.assertIn("call=1", self.status(), "the call keeps its speech")
        self.assertSilent()
        self.network(0); self.network(1)                         # the next request asks again and is told
        self.assertIn("ringback failed", "".join(self.owner_errors))
        self.assertFalse(self.ringback_on())
        self.faults_file.write_text("")
        self.network(0); self.network(1)
        self.assertTrue(self.ringback_on()); self.assertGrows(1)
        self.assertNoWriteAfterClose()

    def test_15_daemon_restart_leaves_nothing_playing_and_the_next_event_recovers(self):
        self.dial_to_alerting()
        self.assertGrows(1)
        self.audio_process.send_signal(signal.SIGKILL); self.audio_process.wait(timeout=10)
        self.assertSilent()
        self.start_audio()
        status = self.status()
        self.assertIn("call=0", status); self.assertIn("ringback=0", status)
        self.assertSilent()
        self.network(0); self.network(1)                         # the next radio change
        status = self.status()
        self.assertIn("call=1", status); self.assertIn("ringback=1", status)
        self.assertGrows(1)

    def test_16_two_calls_a_waiting_call_and_the_held_party_leaving_keep_the_right_stream(self):
        self.calls("1:0")
        self.dial_to_alerting(2, held="1:1")
        self.assertGrows(1)
        self.calls("1:1,2:3,3:5")                                # a third call waits
        self.assertTrue(self.ringback_on(), "the waiting call does not take the tone away")
        self.assertEqual(self.size(2), 0, "no ring on the loudspeaker over a call")
        self.calls("2:3,3:5")                                    # the held party hangs up
        self.assertTrue(self.ringback_on()); self.assertGrows(1)
        self.calls("2:0,3:5")                                    # B answered; call 3 still waits:
        self.assertTrue(self.ringback_on(), "the call-waiting tone takes over")
        self.calls("2:0")                                        # the waiting caller gives up
        self.assertFalse(self.ringback_on()); self.assertSilent()
        self.assertIn("call=1", self.status())

    def test_16b_a_call_ringing_beside_a_held_one_plays_the_waiting_tone_never_the_ring(self):
        """Stock rings here; the held call keeps speech open, so the waiting tone stands in, never the ring on
        the loudspeaker, and it stops when the ringing call leaves the list."""
        self.calls("1:0")
        self.calls("1:1,2:5")
        self.assertTrue(self.ringback_on(), "a call ringing beside a held one is heard in the earpiece")
        self.assertEqual(self.size(2), 0, "no ring on the loudspeaker over a call")
        self.calls("1:1")
        self.assertFalse(self.ringback_on())
        self.assertIn("call=1", self.status())

    def test_17_a_repeated_request_keeps_the_running_tone(self):
        self.dial_to_alerting()
        self.wait_for_audio(1, 1000)
        self.network(1); self.calls("1:3")                       # duplicate indications and lists
        self.assertEqual(self.request("ringback 311"), "OK\n")
        self.wait_for_audio(1, 6500)
        expected = [(i % 2 == 0, ms) for i, ms in enumerate(ANSI[1])]
        self.assertEqual(runs(self.samples(1, ms=6000)), expected, "not restarted by a duplicate")

    def test_18_radio_loss_clears_everything_and_the_tone_needs_speech(self):
        self.assertEqual(self.request("ringback 311"), "ERROR no call\n")
        self.dial_to_alerting()
        self.assertGrows(1)
        Path(str(self.radio_socket) + ".calls").unlink()         # supervisor: backend lost, snapshot removed
        self.radio.send_signal(signal.SIGKILL); self.radio.wait(timeout=10)
        self.owner()
        status = self.status()
        self.assertIn("call=0", status); self.assertIn("ringback=0", status)
        self.assertSilent(); self.assertNoWriteAfterClose()


if __name__ == "__main__":
    unittest.main(verbosity=2)
