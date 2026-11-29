"""The Recorder app (stock TctSoundRecorder), the real GUI under qemu: Menu's Recorder opens the
recorder; Record starts flip-media record into phone storage's Recordings; Stop keeps it (no Attach, no delete);
Recordings opens that folder in Files; Back while recording asks before discarding."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
LEFT, OK, BACK = 139, 28, 158


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class Recorder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, seconds=8, media="OK\n"):
        with tempfile.TemporaryDirectory(prefix="flip-recorder-") as directory:
            root = Path(directory)
            (root / "files").mkdir(); (root / "mock").mkdir(); (root / "events").touch()
            (root / "mock/flip-media").write_text(media)
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"),
                       FLIP_FILE_ROOT=str(root / "files"), FLIPUI_JOB_LOG=str(root / "jobs"), FLIPUI_KEYSCRIPT=keys,
                       FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_THEME="light")
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            jobs = (root / "jobs").read_text() if (root / "jobs").exists() else ""
            return jobs, (root / "files/Recordings").is_dir()

    OPEN = "28:900,105:400,5:300,28:1200"     # Menu, its second page, the fourth tile (key 4), Open: Recorder

    def test_record_keeps_the_recording_in_recordings(self):
        jobs, _ = self.run_ui(f"{self.OPEN},{OK}:2500")
        record = [line for line in jobs.splitlines() if line.startswith("flip-media record --session ")]
        self.assertEqual(len(record), 1, jobs)
        self.assertIn("/Recordings/Voice note ", record[0])
        self.assertNotIn("record-stop", jobs)                 # it finished by itself: nothing discarded

    def test_recordings_opens_the_folder_in_files(self):
        _, made = self.run_ui(f"{self.OPEN},{LEFT}:1500")
        self.assertTrue(made)

    # Leaving at the end stops a recording too, so "record-stop" alone proves nothing: what follows tells the pages
    # apart. After Discard the Menu is back (the Recorder tile focused): Open and Record start a second recording.
    # After Cancel the recorder still records: the centre key stops it, no second recording.
    def test_back_while_recording_asks_and_discard_leaves_the_recorder(self):
        jobs, _ = self.run_ui(f"{self.OPEN},{OK}:1500,{BACK}:1000,{LEFT}:1500,{OK}:1200,{OK}:1500", seconds=11, media="#hang\n")
        self.assertEqual(jobs.count("flip-media record --session "), 2, jobs)

    def test_back_while_recording_then_cancel_keeps_recording(self):
        jobs, _ = self.run_ui(f"{self.OPEN},{OK}:1500,{BACK}:1000,{BACK}:1500,{OK}:1200,{OK}:1500", seconds=11, media="#hang\n")
        self.assertEqual(jobs.count("flip-media record --session "), 1, jobs)
        self.assertIn("record-stop", jobs)

if __name__ == "__main__":
    unittest.main()
