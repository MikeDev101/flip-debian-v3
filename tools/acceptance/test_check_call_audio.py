"""check-call-audio.sh against fixture trees: each cause of a silent earpiece is named, nothing unreadable counts
as passed, and no number from the call list is printed.   python3 -I tools/acceptance/test_check_call_audio.py"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-call-audio.sh"
NUMBER = "+15550100123"


class CallAudioCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-call-audio-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); (self.root / "bin").mkdir(); (self.root / "device").mkdir()
        self.mixer = dict(Voice_Amp_Switch=1, Receiver_Speaker_Switch=0, Speaker_Amp_Switch=0, Ext_Speaker_Amp_Switch=0,
                          Handset_PGA_GAIN=7, Hac_Switch=0)
        self.volume = "70"                                                    # level 5: narrowband index 7, wideband 8
        self.status = "call=1 output=1 volume=70 muted=0 recording=0 paused=0"
        self.calls = f'123\n+FLIPCALL: 0,0,1,"{NUMBER}"\n'
        self.pcm = {"pcm2p": "RUNNING", "pcm2c": "RUNNING", "pcm0p": "closed"}
        self.amixer = True

    def run_check(self):
        values = self.root / "mixer"; values.mkdir(exist_ok=True)
        for old in values.iterdir(): old.unlink()
        for name, value in self.mixer.items(): (values / name).write_text(str(value))
        stub = self.root / "bin/amixer"
        if self.amixer:
            stub.write_text(f'#!/bin/sh\n[ "$1" = cget ] || exit 9\nname=${{2#name=}}\n[ -r "{values}/$name" ] || exit 1\n'
                            f'echo "numid=1,iface=MIXER,name=\'$name\'"; echo "  : values=$(cat "{values}/$name")"\n'); stub.chmod(0o755)
        elif stub.exists(): stub.unlink()
        (self.root / "bin/audio-status").write_text(f"#!/bin/sh\necho '{self.status}'\necho OK\n" if self.status is not None else "#!/bin/sh\nexit 1\n")
        (self.root / "bin/audio-status").chmod(0o755)
        if self.calls is None: (self.root / "calls").unlink(missing_ok=True)
        else: (self.root / "calls").write_text(self.calls)
        (self.root / "device/earpiece").write_text("1\n")
        if self.volume is None: (self.root / "volume").unlink(missing_ok=True)
        else: (self.root / "volume").write_text(self.volume + "\n")
        asound = self.root / "asound"
        subprocess.run(["rm", "-rf", str(asound)], check=True)
        for name, state in self.pcm.items():
            sub = asound / "card0" / name / "sub0"; sub.mkdir(parents=True)
            (sub / "status").write_text("closed\n" if state == "closed" else f"state: {state}\nowner_pid: 1\n")
            (sub / "info").write_text(f"card: 0\ndevice: 2\nstream: {'PLAYBACK' if name.endswith('p') else 'CAPTURE'}\nid: Voice_MD1\nname: Voice MD1\n")
        env = dict(PATH=f"{self.root}/bin:/usr/bin:/bin", FLIP_AUDIO_STATUS=str(self.root / "bin/audio-status"), FLIP_ASOUND=str(asound),
                   FLIP_CALLS=str(self.root / "calls"), FLIP_DEVICE_DIR=str(self.root / "device"), FLIP_VOLUME_FILE=str(self.root / "volume"), FLIP_AMIXER="amixer" if self.amixer else "no-such-mixer-tool")
        result = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=20)
        self.assertNotIn(NUMBER, result.stdout + result.stderr); self.assertNotIn("5550100", result.stdout)
        return result.returncode, result.stdout

    def lines(self, out, kind): return [l for l in out.splitlines() if l.startswith(kind)]

    def test_a_healthy_earpiece_call_passes_and_still_asks_for_ears(self):
        code, out = self.run_check()
        self.assertEqual(code, 0, out); self.assertEqual(self.lines(out, "FAIL"), [])
        self.assertEqual(len(self.lines(out, "PASS")), 4, out)
        self.assertIn("gain index 7 (1 dB) is the stock value for call level 5", out); self.assertIn("Voice MD1 (PLAYBACK)", out)
        self.assertTrue(self.lines(out, "TODO  ears"), out)                     # never "it works"

    def test_no_speech_route_is_cause_a(self):
        self.status = "call=0 output=2 volume=70 muted=0 recording=0 paused=0"
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("cause A", out)
        self.status = None
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("no status: cause A", out)

    def test_route_without_running_pcm_is_cause_b(self):
        self.pcm = {"pcm2p": "SETUP", "pcm2c": "closed"}
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("cause B", out)
        self.assertFalse(self.lines(out, "TODO  ears"))

    def test_amplifier_off_or_gain_at_the_floor_is_cause_c(self):
        self.mixer["Voice_Amp_Switch"] = 0
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("amplifier off", out)
        self.mixer.update(Voice_Amp_Switch=1, Handset_PGA_GAIN=19)
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("-40 dB", out)

    def test_the_gain_must_be_the_stock_value_of_the_level_in_force(self):
        for volume, gain, ok in (("70", 8, True), ("10", 18, True), ("100", 1, True), ("100", 2, True), (None, 10, True), (None, 11, True), ("60", 7, True), ("60", 10, False), ("85", 4, True), ("86", 1, True), ("86", 4, False),
                                 ("0", 18, True), ("70", 10, False), ("100", 4, False), ("10", 16, False), ("garbage", 10, True), ("garbage", 7, False)):
            with self.subTest(volume=volume, gain=gain):
                self.volume = volume; self.mixer["Handset_PGA_GAIN"] = gain
                code, out = self.run_check()
                self.assertEqual(code, 0 if ok else 1, out)
                self.assertEqual("did not reach the analog side" in out, not ok, out)

    def test_loudspeaker_route_checks_the_loudspeaker_amplifiers(self):
        self.status = "call=2 output=2 volume=70 muted=0 recording=0 paused=0"; self.mixer.update(Voice_Amp_Switch=0)
        code, out = self.run_check(); self.assertEqual(code, 1, out); self.assertIn("no loudspeaker amplifier", out)
        self.mixer["Ext_Speaker_Amp_Switch"] = 1
        code, out = self.run_check(); self.assertEqual(code, 0, out); self.assertIn("a loudspeaker amplifier is on", out)

    def test_what_cannot_be_read_is_todo_never_pass(self):
        self.amixer = False; self.pcm = {}; self.calls = None
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.lines(out, "TODO")), 4, out)                  # call list, pcm, mixer, ears
        self.assertEqual(len(self.lines(out, "PASS")), 1, out)                  # only the service's own status
        self.amixer = True; del self.mixer["Handset_PGA_GAIN"]; del self.mixer["Voice_Amp_Switch"]
        code, out = self.run_check(); self.assertEqual(len(self.lines(out, "TODO  mixer")), 2, out)

    def test_run_without_a_call_says_so(self):
        self.calls = "123\n+FLIPCALL: idle\n"
        code, out = self.run_check(); self.assertGreaterEqual(code, 1); self.assertIn("no call in the radio's list", out)


if __name__ == "__main__":
    unittest.main()
