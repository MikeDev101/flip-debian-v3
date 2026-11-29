"""Test initial-attach APN selection and the raw modem APN table.

Usage: python3 -I tools/telephony/test_flip_carrier_ia.py [PATH-TO-flip-carrier]
"""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "build/rootfs-overlay"
TARGET = pathlib.Path(sys.argv.pop(1)) if len(sys.argv) > 1 else OVERLAY / "usr/local/sbin/flip-carrier"
sys.path.insert(0, str(OVERLAY / "usr/local/lib/flip"))
loader = SourceFileLoader("flipcarrier_ia", str(TARGET))
carrier = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(carrier)
DB = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json").read_text())
OVR = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carrier-overrides.json").read_text())


def sim(gid="BA01500000000000FFFF", imsi="311480000000000"):
    return dict(imsi=imsi, mnc_digits=3, gid1=gid, gid2="", spn="", iccid="")


class IA(unittest.TestCase):
    def test_us_mobile_attaches_on_ims_apn(self):
        cfg = carrier.select(sim(), DB, OVR)
        self.assertEqual(cfg["carrier_id"], 2641)
        self.assertEqual(carrier.ia_profile(cfg)["apn"], "VZWIMS")

    def test_falls_back_to_default_without_ia_type(self):
        cfg = {"profiles": {"default": {"apn": "internet", "type": "default"}, "ims": None, "mms": None}}
        self.assertEqual(carrier.ia_profile(cfg)["apn"], "internet")

    def test_apn_table_matches_stock_ril_format(self):
        cfg = carrier.select(sim(), DB, OVR)
        cmds = carrier.apn_table_commands(cfg)
        self.assertEqual(cmds[:2], ["AT+EAPNLOCK=1", "AT+EAPNSET"])
        self.assertEqual(cmds[-1], "AT+EAPNLOCK=0")
        self.assertIn('AT+EAPNSET="VZWIMS",1,"",""', cmds)
        ims = [c for c in cmds if c.startswith('AT+EAPNSET="VZWIMS",2,')][0]
        self.assertIn('"type=ia,ims;protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;', ims)
        self.assertTrue(ims.endswith('bearer_bitmask=2147352575;inactive_timer=0"'))
        rows = cmds[2:-1]
        self.assertEqual(len(rows) % 2, 0)
        apns = set()
        for credentials, parameters in zip(rows[::2], rows[1::2]):
            apn = credentials.split('"')[1]
            self.assertNotIn(apn.lower(), apns)
            self.assertTrue(credentials.startswith(f'AT+EAPNSET="{apn}",1,'))
            self.assertTrue(parameters.startswith(f'AT+EAPNSET="{apn}",2,'))
            apns.add(apn.lower())
        self.assertTrue({"vzwinternet", "vzwims", "vzwapp", "vzwadmin"} <= apns)

    def test_apply_order_and_unlock_on_failure(self):
        cfg = carrier.select(sim(), DB, OVR)
        sent = []

        def fake_at(cmd, fail_on=None):
            sent.append(cmd)
            return "ERROR" if fail_on and cmd.startswith(fail_on) else "OK"
        with patch.dict(os.environ, FLIP_CARRIER_APN_TABLE="1", FLIP_CARRIER_TYPED_PROFILES="0"):
            with patch.object(carrier, "at", fake_at):
                carrier.apply(cfg)
            self.assertEqual(sent[0], "AT+CGDCONT?")
            self.assertTrue(sent[1].startswith("AT+CGDCONT=1"))
            self.assertIn("AT+EAPNLOCK=1", sent)
            self.assertEqual(sent[-2], "AT+EAPNLOCK=0")
            self.assertTrue(sent[-1].startswith('AT+EIAAPN="VZWIMS"'))
            sent.clear()
            with patch.object(carrier, "at", lambda cmd: fake_at(cmd, fail_on='AT+EAPNSET="VZWIMS",2')):
                with self.assertRaises(RuntimeError):
                    carrier.apply(cfg)
            self.assertEqual(sent[-1], "AT+EAPNLOCK=0")


class AllCarriers(unittest.TestCase):
    def test_every_database_network_gets_a_profile(self):
        ops = sorted({(a["mcc"], a["mnc"]) for a in DB["apns"] if a.get("mcc") and a.get("mnc")})
        failed = []
        for mcc, mnc in ops:
            s = dict(imsi=mcc + mnc + "0" * (15 - len(mcc + mnc)), mnc_digits=len(mnc),
                     gid1="", gid2="", spn="", iccid="")
            try:
                cfg = carrier.select(s, DB, OVR)
                carrier.apn_table_commands(cfg)
                carrier.ia_profile(cfg)
            except Exception as e:
                failed.append((mcc + mnc, str(e)))
        self.assertEqual(failed, [])
        self.assertGreater(len(ops), 1200)

    def test_carrier_id_mismatch_falls_back_to_operator_rows(self):
        cfg = carrier.select(dict(imsi="202010000000000", mnc_digits=2, gid1="", gid2="", spn="", iccid=""), DB, OVR)  # Cosmote GR
        self.assertEqual(cfg["profiles"]["default"]["apn"], "internet")

    def test_unknown_network_uses_network_default_apn(self):
        known = {a["mcc"] + a["mnc"] for a in DB["apns"] if a.get("mcc") and a.get("mnc")}
        plmn = next(p for p in ("99801", "99701", "99601") if p not in known)   # the stock DB even has 999/99
        cfg = carrier.select(dict(imsi=plmn + "0000000000", mnc_digits=2, gid1="", gid2="", spn="", iccid=""), DB, OVR)
        self.assertEqual(cfg["profiles"]["default"]["apn"], "")
        self.assertEqual(cfg["profiles"]["default"]["network_default"], "true")
        cmds = carrier.apn_table_commands(cfg)
        self.assertIn('AT+EAPNSET="ims",1,"",""', cmds)        # default IMS entry like the stock RIL

    def test_unmatched_mvno_only_network_uses_network_default(self):
        # a network whose only rows are MVNO-matched (first such 2-digit-MNC PLMN in the database, so the test
        # follows database updates); a SIM without that match must not borrow them
        rows = {}
        for a in DB["apns"]:
            if a.get("mcc") and a.get("mnc") and "default" in a.get("type", ""):
                rows.setdefault(a["mcc"] + a["mnc"], []).append(a)
        plmn = next(p for p in sorted(rows) if len(p) == 5 and all(a.get("mvno_type") and not a.get("carrier_id") for a in rows[p])
                    and not any(q != p and (q.startswith(p) or p.startswith(q)) for q in rows))
        cfg = carrier.select(dict(imsi=plmn + "0000000000", mnc_digits=2, gid1="", gid2="", spn="", iccid=""), DB, OVR)
        self.assertEqual(cfg["profiles"]["default"]["apn"], "")
        self.assertEqual(cfg["profiles"]["default"]["network_default"], "true")

    def test_default_ims_added_only_when_missing(self):
        cfg = carrier.select(sim(), DB, OVR)                       # US Mobile has VZWIMS
        self.assertNotIn('AT+EAPNSET="ims",1,"",""', carrier.apn_table_commands(cfg))


if __name__ == "__main__":
    unittest.main(verbosity=2)
