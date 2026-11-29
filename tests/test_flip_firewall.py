"""build/rootfs-overlay/usr/local/sbin/flip-firewall against a model of iptables-legacy (its restore, -C/-I/-D/-F/-X
and save, one state file per family): start installs one jump per family and the same rules however often it runs;
the rules keep USB and loopback open, ssh to USB only, Wi-Fi default deny with ICMP and DHCP before the state match;
stop removes exactly what start made and leaves other rules (the hotspot's) alone; status and failures are reported.
The rules themselves were also loaded by the real iptables-legacy (docs/platform/firewall.md) and run on the phone."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIREWALL = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-firewall"
# iptables-legacy, as far as flip-firewall uses it: argv0 ends in -restore for the restore program
MODEL = r'''#!/usr/bin/env python3
import json, os, sys
state_file = os.environ["MODEL_DIR"] + "/" + os.path.basename(sys.argv[0]).replace("-restore", "") + ".json"
state = json.load(open(state_file)) if os.path.exists(state_file) else {"INPUT": []}
if os.path.exists(os.environ["MODEL_DIR"] + "/broken"):
    sys.exit(4)
def save():
    json.dump(state, open(state_file, "w"))
if sys.argv[0].endswith("-restore"):
    assert sys.argv[1:] == ["--noflush"], sys.argv
    for line in sys.stdin.read().splitlines():
        if line.startswith(":"):
            state[line[1:].split()[0]] = []
        elif line.startswith("-A "):
            chain, rule = line[3:].split(" ", 1)
            if chain not in state: sys.exit(1)
            state[chain].append(rule)
    save(); sys.exit(0)
op, chain, rule = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else ""), " ".join(sys.argv[3:])
if op == "-C": sys.exit(0 if rule in state.get(chain, []) else 1)
if op == "-I":
    rule = " ".join(sys.argv[4:]); state[chain].insert(int(sys.argv[3]) - 1, rule); save(); sys.exit(0)
if op == "-D":
    if rule not in state.get(chain, []): sys.exit(1)
    state[chain].remove(rule); save(); sys.exit(0)
if op == "-F":
    if chain not in state: sys.exit(1)
    state[chain] = []; save(); sys.exit(0)
if op == "-X":
    if chain not in state or state[chain] or any("-j " + chain in r for c in state.values() for r in c): sys.exit(1)
    del state[chain]; save(); sys.exit(0)
sys.exit(2)
'''


class Firewall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-firewall-"); self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for name in ("iptables-legacy", "iptables-legacy-restore", "ip6tables-legacy", "ip6tables-legacy-restore"):
            (self.dir / name).write_text(MODEL); (self.dir / name).chmod(0o755)
        self.env = dict(os.environ, MODEL_DIR=str(self.dir), FLIP_IPTABLES=str(self.dir / "iptables-legacy"),
                        FLIP_IP6TABLES=str(self.dir / "ip6tables-legacy"))

    def run_fw(self, *args):
        return subprocess.run(["sh", str(FIREWALL), *args], env=self.env, capture_output=True, text=True, timeout=30)

    def table(self, family):
        path = self.dir / f"{'ip6' if family == 6 else 'ip'}tables-legacy.json"
        return json.loads(path.read_text()) if path.exists() else {"INPUT": []}

    def test_start_is_idempotent_and_the_rules_are_right(self):
        self.assertEqual(self.run_fw("status").stdout.strip(), "off")
        for _ in range(3):
            self.assertEqual(self.run_fw("start").returncode, 0)
        for family in (4, 6):
            t = self.table(family)
            self.assertEqual(t["INPUT"].count("-j flip_in"), 1)
            self.assertEqual(t["flip_in"], ["-i lo -j RETURN", "-i rndis+ -j RETURN", "-i usb+ -j RETURN",
                                            "-p tcp --dport 22 -j DROP", "-i wlan+ -j flip_wifi_in"])
            wifi = t["flip_wifi_in"]
            icmp, dhcp = ("-p icmp", "--sport 67 --dport 68") if family == 4 else ("-p ipv6-icmp", "--sport 547 --dport 546")
            self.assertTrue(wifi[0].startswith(icmp) and dhcp in wifi[1], wifi)        # before the state match
            self.assertIn("ESTABLISHED,RELATED", wifi[2]); self.assertEqual(wifi[-1], "-j DROP"); self.assertEqual(len(wifi), 4)
            self.assertFalse(any("ccmni" in r for r in t["flip_in"] + wifi))         # cellular as stock
        done = self.run_fw("status"); self.assertEqual((done.stdout.strip(), done.returncode), ("on", 0))

    def test_stop_removes_only_its_own(self):
        self.run_fw("start")
        subprocess.run([str(self.dir / "iptables-legacy"), "-I", "INPUT", "1", "-i", "ap0", "-j", "ACCEPT"], env=self.env, check=True)
        self.assertEqual(self.run_fw("stop").returncode, 0)
        self.assertEqual(self.table(4), {"INPUT": ["-i ap0 -j ACCEPT"]})
        self.assertEqual(self.table(6), {"INPUT": []})
        done = self.run_fw("status"); self.assertEqual((done.stdout.strip(), done.returncode), ("off", 1))
        self.assertEqual(self.run_fw("stop").returncode, 0)                          # stopping twice is fine

    def test_one_family_on_is_not_on(self):
        self.run_fw("start")
        subprocess.run([str(self.dir / "ip6tables-legacy"), "-D", "INPUT", "-j", "flip_in"], env=self.env, check=True)
        self.assertEqual(self.run_fw("status").stdout.strip(), "off")
        self.run_fw("start"); self.assertEqual(self.run_fw("status").stdout.strip(), "on")   # start repairs it

    def test_a_failure_is_reported(self):
        (self.dir / "broken").touch()
        done = self.run_fw("start")
        self.assertNotEqual(done.returncode, 0); self.assertIn("IPv4 rules not installed", done.stderr)
        self.assertIn("IPv6 rules not installed", done.stderr)


if __name__ == "__main__":
    unittest.main()
