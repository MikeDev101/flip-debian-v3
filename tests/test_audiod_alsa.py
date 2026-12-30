"""flip-audiod's ALSA backend on the host: tests/audiod_alsa.c, and what reaches the card."""
import array
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Backend(unittest.TestCase):
    def test_the_amplifier_is_switched_rarely_and_in_silence(self):
        with tempfile.TemporaryDirectory() as work:
            binary, card, config = Path(work, "test"), Path(work, "card.raw"), Path(work, "asound.conf")
            subprocess.run(["gcc", "-g", "-Wall", "-Wextra", "-Werror", "-pthread", "-fsanitize=address,undefined", "-o", binary,
                            ROOT / "tests/audiod_alsa.c", "-lasound"], check=True)
            config.write_text('''pcm.flip { type plug slave { pcm { type file file "%s" format raw slave.pcm "null" } format S16_LE rate 48000 channels 2 } }\n''' % card)
            done = subprocess.run([binary], env={**os.environ, "ALSA_CONFIG_PATH": "/usr/share/alsa/alsa.conf:%s" % config}, capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout), (0, "speaker switching: OK\n"), done.stderr)
            samples = array.array("h", card.read_bytes())
            self.assertEqual(samples[0], 0)                                     # silence comes first
            self.assertIn(1000, samples)
            self.assertEqual(samples[0::2], samples[1::2])                      # mono is on both sides


if __name__ == "__main__":
    unittest.main()
