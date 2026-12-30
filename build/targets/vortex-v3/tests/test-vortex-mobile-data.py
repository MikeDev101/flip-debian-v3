#!/usr/bin/env python3
"""Host test of vortex-mobile-data with the real flip-carrier and carriers.json, and stand-ins for nmcli and mmcli in a
temporary root. Touches no network. Not covered: NetworkManager, ModemManager and the path unit themselves."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
PROGRAM = HERE.parent / "rootfs/overlay/usr/local/sbin/vortex-mobile-data"
SHARE = REPO / "build/rootfs-overlay/usr/share/flip"
# NetworkManager as far as it is used: one connection in a file, "up" fails when told to
NMCLI = r'''#!/usr/bin/env python3
import json, os, sys
root = os.environ["VORTEX_ROOT"]; a = sys.argv[1:]
path = root + "/nm.json"; con = json.load(open(path)) if os.path.exists(path) else None
open(root + "/log", "a").write(" ".join(a) + "\n")
if a[0] == "-g":
    if not con: sys.exit(10)
    print("\n".join("activated" if k == "GENERAL.STATE" and con.get("up") else con.get(k, "") for k in a[1].split(",")))
elif "down" in a: con["up"] = False
elif "up" in a:
    if os.path.exists(root + "/refuse"): sys.exit(4)
    con["up"] = True
else:
    pairs = a[a.index("modify") + 2:] if "modify" in a else a[2:]
    con = {**(con or {}), **dict(zip(pairs[::2], pairs[1::2]))}
if con: json.dump(con, open(path, "w"))
'''
MMCLI = '#!/bin/sh\n[ -e "$VORTEX_ROOT/sim.json" ] && cat "$VORTEX_ROOT/sim.json"\n'


class MobileData(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for d in ("etc/flip", "run/vortex-modem", "run/flip", "bin"):
            (self.root / d).mkdir(parents=True)
        for name, text in (("nmcli", NMCLI), ("mmcli", MMCLI)):
            (self.root / "bin" / name).write_text(text)
            (self.root / "bin" / name).chmod(0o755)
        (self.root / "run/vortex-modem/ready").touch()
        self.sim("310260")

    def sim(self, operator, **more):
        # made-up subscriber
        self.root.joinpath("sim.json").write_text(json.dumps({"sim": {"properties": {
            "imsi": (operator + "000000000000")[:15], "iccid": "8900000000000000000", "operator-code": operator,
            "operator-name": "--", "gid1": "--", "gid2": "--", "preferred-networks": [], **more}}}))

    def switch(self, name, value):
        (self.root / "etc/flip" / name).write_text(f"{value}\n")

    def start(self, **more):
        return subprocess.Popen(["python3", "-IB", PROGRAM], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={
            **os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", "VORTEX_ROOT": str(self.root),
            "VORTEX_CARRIER": str(REPO / "build/rootfs-overlay/usr/local/sbin/flip-carrier"),
            "FLIP_CARRIER_DATA": str(SHARE / "carriers.json"), "FLIP_CARRIER_OVERRIDES": str(SHARE / "carrier-overrides.json"),
            **more})

    def run_it(self, code=0, **more):
        done = self.start(**more)
        done.stdout, done.stderr = done.communicate(timeout=40)
        self.assertEqual(done.returncode, code, done.stderr)
        self.assertNotIn("000000000", done.stdout + done.stderr + self.log())        # never the subscriber
        return done.stdout

    def log(self):
        path = self.root / "log"
        return path.read_text() if path.exists() else ""

    @property
    def con(self):
        return json.loads((self.root / "nm.json").read_text())

    @property
    def problem(self):
        path = self.root / "run/flip-mobile-data"
        return path.read_text() if path.exists() else None

    def test_on_by_default_with_the_sims_apn(self):
        self.run_it()
        con = self.con
        self.assertTrue(con["up"])
        self.assertEqual((con["gsm.apn"], con["connection.autoconnect"], con["gsm.home-only"]), ("fast.t-mobile.com", "yes", "yes"))
        saved = json.loads((self.root / "etc/flip/carrier.json").read_text())
        self.assertEqual(saved["carrier"], "T-Mobile - US")

    def test_the_dialers_policy_is_published_for_the_group(self):
        """Without it the dialer sends no service code (USSD); the interface reads it through the group radio."""
        self.run_it()
        path = self.root / "run/flip/dial-policy"
        text = path.read_text()
        self.assertTrue(text.startswith("flip-dial-policy 1\ntwo ") and text.endswith("end\n"), text)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_the_voicemail_policy_is_published_for_this_sim(self):
        """flip-voicemail-number refuses a policy of another SIM: it names this one by the carrier bundle's fingerprint."""
        self.run_it()
        published = json.loads((self.root / "run/flip/voicemail-config.json").read_text())
        saved = json.loads((self.root / "etc/flip/carrier.json").read_text())
        self.assertEqual(published["identity"], saved["sim_fingerprint"])
        self.assertIsInstance(published["policy"], dict)
        self.sim("310410")                                   # another SIM: its own identity, never the last one's
        self.run_it()
        again = json.loads((self.root / "run/flip/voicemail-config.json").read_text())
        self.assertNotEqual(again["identity"], published["identity"])

    @property
    def settings(self):
        path = self.root / "run/flip/carrier-config.json"
        return json.loads(path.read_text()) if path.exists() else None

    def test_the_carriers_settings_follow_the_sim(self):
        """flip-ut asks them whether the carrier keeps call settings itself; the interface, another user, reads them."""
        self.run_it()
        path = self.root / "run/flip/carrier-config.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertIs(self.settings["carrier_supports_ss_over_ut_bool"], True)              # T-Mobile US
        for row in ("call_forwarding_visibility_bool", "additional_settings_call_waiting_visibility_bool"):
            self.assertIs(self.settings[row], True)
        self.sim("26202")                                    # Vodafone DE: its stock file does not name the service
        self.run_it()
        self.assertIs(self.settings["carrier_supports_ss_over_ut_bool"], False)

    def test_no_sim_keeps_no_carriers_settings(self):
        self.run_it()
        self.assertTrue(self.settings)
        (self.root / "sim.json").unlink()
        program = self.start()
        self.addCleanup(program.kill)
        end = time.monotonic() + 20
        while self.settings is not None and time.monotonic() < end:
            time.sleep(0.05)
        self.assertIsNone(self.settings)
        self.assertIsNone(program.poll(), "it still waits for a SIM")
        self.sim("310260")
        program.communicate(timeout=40)
        self.assertEqual((program.returncode, self.settings["carrier_supports_ss_over_ut_bool"]), (0, True))
        (self.root / "run/vortex-modem/ready").unlink()      # the modem went
        self.run_it()
        self.assertIsNone(self.settings)

    def test_no_carrier_configuration_or_a_damaged_one(self):
        self.run_it()                                        # settings that must not stay
        stock = self.root / "stock"
        (stock / "assets").mkdir(parents=True)
        for damaged in (False, True):
            with self.subTest(damaged=damaged):
                if damaged:
                    (stock / "assets/carrier_config_carrierid_1_T-Mobile-US.xml").write_text("<carrier_config")
                (self.root / "nm.json").unlink()
                self.run_it(FLIP_CC_DIR=str(stock))
                self.assertEqual(self.settings, {})
                self.assertTrue(self.con["up"])
                self.assertTrue((self.root / "run/flip/dial-policy").exists())

    def test_no_folder_no_policy_and_data_still_set(self):
        (self.root / "run/flip").rmdir()
        self.run_it()
        self.assertFalse((self.root / "run/flip/dial-policy").exists())
        self.assertFalse((self.root / "run/flip/voicemail-config.json").exists())
        self.assertIsNone(self.settings)
        self.assertTrue(self.con["up"])

    def test_other_operators(self):
        for operator, apn in (("20801", "orange"), ("26202", "web.vodafone.de"), ("23415", "wap.vodafone.co.uk")):
            with self.subTest(operator):
                self.sim(operator)
                self.run_it()
                self.assertEqual(self.con["gsm.apn"], apn)

    def test_a_virtual_operator_by_its_group(self):
        rows = json.loads((SHARE / "carriers.json").read_text())["apns"]
        row = next(r for r in rows if r.get("mvno_type") == "gid" and "default" in r.get("type", "") and r.get("apn")
                   and r.get("mcc") and "," not in r["mvno_match_data"] and len(r["mvno_match_data"]) == 4)
        self.sim(row["mcc"] + row["mnc"], gid1=row["mvno_match_data"].lower() + "ff" * 60)
        self.run_it()
        names = {r["apn"] for r in rows if r.get("mvno_match_data", "").upper() == row["mvno_match_data"].upper()}
        self.assertIn(self.con["gsm.apn"], names)

    def test_off_and_on(self):
        self.run_it()
        self.switch("mobile_data", 0)
        self.run_it()
        self.assertEqual((self.con["up"], self.con["connection.autoconnect"]), (False, "no"))
        self.switch("mobile_data", 1)
        self.run_it()
        self.assertEqual((self.con["up"], self.con["connection.autoconnect"]), (True, "yes"))

    def test_off_from_the_start_connects_nothing(self):
        self.switch("mobile_data", 0)
        self.run_it()
        self.assertNotIn(" up ", self.log())
        self.assertNotIn(" down ", self.log())

    def test_nothing_new_leaves_a_connection_alone(self):
        self.run_it()
        before = self.log().count(" up ")
        self.run_it()
        self.assertEqual(self.log().count(" up "), before)
        self.assertNotIn("modify", self.log())

    def test_roaming_applies_to_a_running_connection(self):
        self.run_it()
        before = self.log().count(" up ")
        self.switch("data_roaming", 1)
        self.run_it()
        self.assertEqual((self.con["gsm.home-only"], self.log().count(" up ")), ("no", before + 1))

    def test_a_refusal_is_told_and_taken_back(self):
        (self.root / "refuse").touch()
        self.run_it()
        self.assertEqual(self.problem, "unavailable\n")
        self.assertEqual(self.con["connection.autoconnect"], "yes")
        self.switch("mobile_data", 0)
        self.run_it()
        self.assertIsNone(self.problem)

    def test_airplane_mode_waits_for_the_radio(self):
        self.switch("flight_mode", 1)
        self.run_it()
        self.assertNotIn(" up ", self.log())
        self.assertEqual((self.con["connection.autoconnect"], self.problem), ("yes", None))

    def test_the_flag_is_taken_first(self):
        flag = self.root / "run/vortex-modem/data-changed"
        for ready in (True, False):
            with self.subTest(ready):
                flag.touch()
                if not ready:
                    (self.root / "run/vortex-modem/ready").unlink()
                self.run_it()
                self.assertFalse(flag.exists(), "systemd would start it for ever")

    def test_no_modem(self):
        (self.root / "run/vortex-modem/ready").unlink()
        self.run_it()
        self.assertEqual(self.log(), "")

    def test_no_apn_known(self):
        self.sim("69901")
        self.run_it()
        self.assertEqual((self.problem, self.con["connection.autoconnect"]), ("unavailable\n", "no"))


if __name__ == "__main__":
    unittest.main()
