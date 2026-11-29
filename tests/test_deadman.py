"""Boot-relative watchdog deadlines with a simulated clock and harmless reboot hooks."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
SCRIPT=ROOT/'build/rootfs-overlay/usr/local/sbin/flip-deadman'

class Deadman(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.run=self.root/'run';self.run.mkdir()
        self.state=self.root/'state';(self.state/'logs').mkdir(parents=True)
        self.uptime=self.root/'uptime';self.clock(0)
        self.reboots=self.root/'reboots';self.proc=None
        self.bin=self.root/'bin';self.bin.mkdir()
        for name in ('reboot','forced'):
            path=self.bin/name;path.write_text(f'#!/bin/sh\necho {name} >> "{self.reboots}"\n');path.chmod(0o755)
        self.samples=self.root/'stat-samples'
        (self.bin/'stat').write_text(f'#!/bin/sh\n/bin/stat "$@"\necho sample >> "{self.samples}"\n');(self.bin/'stat').chmod(0o755)
        (self.bin/'sync').write_text('#!/bin/sh\nexit 0\n');(self.bin/'sync').chmod(0o755)
        self.addCleanup(self.stop)
    def stop(self):
        if self.proc:
            if self.proc.poll() is None:self.proc.terminate()
            self.proc.wait(timeout=2);self.proc.stderr.close()
    def clock(self,seconds):
        temp=self.uptime.with_suffix('.tmp');temp.write_text(f'{seconds}.00 0.00\n');temp.replace(self.uptime)
    def wait(self,predicate):
        until=time.monotonic()+3
        while not predicate():
            if time.monotonic()>=until:self.fail('watchdog test deadline')
            time.sleep(.01)
    def samples_after(self):
        count=len(self.samples.read_text().splitlines()) if self.samples.exists() else 0
        self.wait(lambda:self.samples.exists() and len(self.samples.read_text().splitlines())>=count+2)
    def start(self,committed=True):
        if committed:
            (self.run/'flip-committed').touch();(self.run/'flip-heartbeat').touch()
            # Reproduce an unset-clock heartbeat before NITZ corrects the clock.
            os.utime(self.run/'flip-heartbeat',(1262304000,1262304000))
        self.proc=subprocess.Popen(['sh',str(SCRIPT)],env=dict(os.environ,
            PATH=str(self.bin)+':'+os.environ['PATH'],FLIP_DEADMAN_RUN=str(self.run),FLIP_DEADMAN_STATE=str(self.state),
            FLIP_DEADMAN_UPTIME=str(self.uptime),FLIP_DEADMAN_KMSG='/dev/null',
            FLIP_DEADMAN_REBOOT=str(self.bin/'reboot'),FLIP_DEADMAN_FORCE_REBOOT=str(self.bin/'forced'),
            FLIP_DEADMAN_FORCE_DELAY='.01',FLIP_DEADMAN_COMMIT_POLL='.01',FLIP_DEADMAN_HEARTBEAT_POLL='.01',
            COMMIT_TIMEOUT='5',HEARTBEAT_TIMEOUT='10'),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        self.wait(lambda:(self.state/'logs/deadman.log').exists())
        if committed:
            self.wait(lambda:'boot committed' in (self.state/'logs/deadman.log').read_text());self.samples_after()
    def alive(self):
        time.sleep(.05);self.assertIsNone(self.proc.poll());self.assertFalse(self.reboots.exists())
    def expired(self):
        self.wait(lambda:self.proc.poll() is not None)
        self.assertEqual(self.proc.returncode,1)
        self.assertEqual(self.reboots.read_text().splitlines(),['reboot','forced'])
    def test_old_and_future_wall_timestamps_do_not_cause_a_reboot(self):
        self.start();self.clock(2);self.alive()
        # the clock moves first: a poll between the two would rightly see the beat at 2 (expiry 12), not 3
        self.clock(3);os.utime(self.run/'flip-heartbeat',(4102444800,4102444800));self.samples_after();self.alive()
        # the poll may have read the clock (2) just before it moved and the new stamp just after: the beat then counts
        # at 2 (expiry 12), else at 3 (expiry 13); either is right, so alive at 11 and expired by 13 (a fixed "alive at
        # 12" failed about one run in three)
        self.clock(11);self.alive();self.clock(13);self.expired()
    def test_real_heartbeat_resets_elapsed_deadline(self):
        self.start();self.clock(8);self.alive()
        (self.run/'flip-heartbeat').touch();self.samples_after()
        self.clock(17);self.alive();self.clock(18);self.expired()
    def test_missing_heartbeat_still_expires(self):
        self.start();(self.run/'flip-heartbeat').unlink();self.clock(10);self.expired()
    def test_uncommitted_boot_uses_elapsed_time(self):
        self.start(committed=False);self.clock(4);self.alive();self.clock(5);self.expired()
    def test_commit_before_deadline_starts_heartbeat_window(self):
        self.start(committed=False);self.clock(4);(self.run/'flip-heartbeat').touch();(self.run/'flip-committed').touch()
        self.wait(lambda:'boot committed' in (self.state/'logs/deadman.log').read_text());self.samples_after()
        self.clock(13);self.alive();self.clock(14);self.expired()

if __name__=='__main__':unittest.main()
