"""The carrier's allowAttachAudio (stock CarrierConfig; false for Verizon and the operators on it, US Mobile among
them): when false the composer's Options have no "Voice note" (stock ComposeMessageActivity builds no audio entry);
an audio file chosen, shared or forwarded into it is refused ("Audio not supported"); flip-mms refuses an audio
attachment kept in a draft from another SIM. The GUI reads /run/flip/carrier-config.json (FLIP_CARRIER_CONFIG here)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_copy_paste as harness                     # noqa: E402  the GUI under qemu, its dumps

ROOT = Path(__file__).resolve().parents[1]
FLIP_MMS = ROOT / "tools/telephony/mms/flip-mms"
LIBS = os.pathsep.join(map(str, (ROOT / "build/rootfs-overlay/usr/local/lib/flip", ROOT / "tools/platform/atomic-file",
                                  ROOT / "tools/telephony/mms")))


@unittest.skipUnless(harness.BINARY.is_file(), "needs build/gui/flip-ui and qemu-arm")
class Composer(unittest.TestCase):
    def options(self, allow):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "carrier-config.json"
            config.write_text(json.dumps({"allowAttachAudio": allow, "call_forwarding_visibility_bool": True}) + "\n")
            menu, = harness.run(f"{harness.NEW_MESSAGE},{harness.LEFT},{harness.MARK}", draft="new\t+15550100100\t\t\t\t\n",
                                extra_env={"FLIP_CARRIER_CONFIG": str(config)})
        return harness.title(menu), harness.rows(menu)

    def test_a_carrier_without_audio_has_no_voice_note(self):
        self.assertEqual(self.options(False), ("Options", ["Image", "Video", "File", "Copy"]))

    def test_a_carrier_with_audio_keeps_it(self):
        self.assertEqual(self.options(True), ("Options", ["Image", "Video", "File", "Voice note", "Copy"]))


class Sender(unittest.TestCase):
    def test_flip_mms_refuses_audio_for_a_carrier_that_allows_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            carrier = dict(carrier="US Mobile", carrier_id=2641, operator="311480",
                           profiles=dict(mms=dict(mmsc="http://mms.example.test/mms")), mms_settings={})
            (tmp / "carrier.json").write_text(json.dumps(carrier))
            (tmp / "note.amr").write_bytes(b"#!AMR\n" + bytes(64))
            (tmp / "store").mkdir()
            env = dict(os.environ, FLIP_CARRIER_JSON=str(tmp / "carrier.json"), FLIP_SMS_STORE=str(tmp / "store"),
                       FLIP_LINE1="5550100100", PYTHONPATH=LIBS, FLIP_DIAL_GUARD=str(tmp / "no-guard"))
            done = subprocess.run([sys.executable, "-B", str(FLIP_MMS), "send", "+15550100101", "--attach",
                                   str(tmp / "note.amr")], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("audio attachments are not allowed by this carrier", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
