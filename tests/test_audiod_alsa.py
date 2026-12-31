"""flip-audiod's ALSA backend on the host: tests/audiod_alsa.c, and what reaches the card."""
import array
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]


class Backend(unittest.TestCase):
    def test_every_sound_reaches_a_headset_in_one_format(self):
        """Without it BlueALSA sets the link up again for a mono sound, and leaves it in mono (2026-12-30)."""
        shipped = Path(__file__).resolve().parent.parent / "build/targets/vortex-v3/rootfs/overlay/etc/asound.conf"
        slave = shipped.read_text().split("pcm.flip_bt {", 1)[1].split("\n}", 1)[0]
        self.assertRegex(slave, r"channels 2\n")
        self.assertRegex(slave, r"rate 48000\n")

    def test_the_amplifier_is_switched_rarely_and_in_silence(self):
        with tempfile.TemporaryDirectory() as work:
            binary, card, config = Path(work, "test"), Path(work, "card.raw"), Path(work, "asound.conf")
            subprocess.run(["gcc", "-g", "-Wall", "-Wextra", "-Werror", "-pthread", "-fsanitize=address,undefined", "-o", binary,
                            ROOT / "tests/audiod_alsa.c", "-lasound"], check=True)
            config.write_text('''pcm.flip { type plug slave { pcm { type file file "%s" format raw slave.pcm "null" } format S16_LE rate 48000 channels 2 } }
pcm.flip_call { type plug slave.pcm "null" }
pcm.flip_bt { type plug slave.pcm "null" }\n''' % card)
            with wave.open(str(Path(work, "song.wav")), "wb") as song:
                song.setnchannels(2); song.setsampwidth(2); song.setframerate(48000); song.writeframes(bytes(48000))
            def run(*arguments):
                return subprocess.run([binary, *arguments], env={**os.environ, "ALSA_CONFIG_PATH": "/usr/share/alsa/alsa.conf:%s" % config}, capture_output=True, text=True, timeout=60)
            done = run()
            self.assertEqual((done.returncode, done.stdout), (0, "speaker switching: OK\n"), done.stderr)
            samples = array.array("h", card.read_bytes())
            self.assertEqual(samples[0], 0)                                     # silence comes first
            self.assertTrue(1000 in samples)
            self.assertEqual(samples[0::2], samples[1::2])                      # mono is on both sides
            done = run(Path(work, "song.wav"))
            self.assertEqual((done.returncode, done.stdout), (0, "calls on a headset: OK\nmedia on a headset: OK\n"), done.stderr)


if __name__ == "__main__":
    unittest.main()
