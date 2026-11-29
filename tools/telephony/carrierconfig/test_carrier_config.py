"""usage: python3 -I tools/telephony/carrierconfig/test_carrier_config.py   (synthetic identities)"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import carrier_config as C  # noqa: E402


def cc(*blocks):
    out = ['<?xml version="1.0" encoding="utf-8"?>', "<carrier_config_list>"]
    for attrs, body in blocks:
        a = "".join(' %s="%s"' % kv for kv in attrs.items())
        out.append("<carrier_config%s>%s</carrier_config>" % (a, body))
    return "\n".join(out + ["</carrier_config_list>"])


def b(name, v):
    return '<boolean name="%s" value="%s"/>' % (name, "true" if v else "false")


def ident(**kw):
    base = dict(mcc="310", mnc="999", imsi="310999123456789", gid1="", gid2="", spn="",
                specific_carrier_id=-1, carrier_id=-1, mccmnc_carrier_id=-1)
    base.update(kw)
    return base


class Synthetic(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        (d / "assets").mkdir()
        (d / "xml").mkdir()
        w = lambda p, s: (d / p).write_text(s)  # noqa: E731
        w("assets/carrier_config_carrierid_7_Spec.xml", cc(({}, b("spec", 1) + b("x", 1))))
        w("assets/carrier_config_carrierid_70_Other.xml", cc(({}, b("seventy", 1))))
        w("assets/carrier_config_carrierid_8_Parent.xml", cc(({}, b("parent", 1) + b("x", 0))))
        w("assets/carrier_config_carrierid_9_Mno.xml", cc(({}, b("mno", 1))))
        w("assets/carrier_config_mccmnc_310999.xml", cc(({}, b("mccmnc", 1))))
        w("assets/carrier_config_carrierid_5_Filters.xml",
          cc(({}, b("base", 1)), ({"gid1": "ab12"}, b("gid", 1)), ({"spn": "null"}, b("nospn", 1)),
             ({"spn": "Brand.*"}, b("brand", 1)), ({"imsi": "310999[0-4].*"}, b("imsilow", 1)),
             ({"cid": "6"}, b("cid6", 1)), ({"device": "gflip6_na_om"}, b("dev", 1)),
             ({"name": "comment only"}, b("named", 1)), ({"unknownattr": "1"}, b("unknown", 1))))
        w("xml/vendor.xml", cc(({"mcc": "310", "mnc": "999", "gid1": "ab12"}, b("x", 1) + b("vendor", 1))))
        w("xml/product.xml", cc(({}, b("vendor", 0))))
        w("xml/vendor_no_sim.xml", cc(({}, b("nosim", 1))))
        (d / "defaults.json").write_text(json.dumps({"defaults": {"spec": False, "dflt": True}}))
        self.d = d

    def tearDown(self):
        self.t.cleanup()

    def L(self, **kw):
        return C.load(ident(**kw), self.d)

    def test_specific_wins_alone_not_merged(self):
        c = self.L(specific_carrier_id=7, carrier_id=8, mccmnc_carrier_id=9)
        self.assertEqual((c.get("spec"), c.get("parent"), c.get("mno"), c.get("x")), (True, None, None, True))
        self.assertNotIn("seventy", c)             # prefix carrierid_7_ must not match carrierid_70_

    def test_parent_then_mno_then_mccmnc_file(self):
        self.assertTrue(self.L(specific_carrier_id=99, carrier_id=8, mccmnc_carrier_id=9)["parent"])
        c = self.L(specific_carrier_id=99, carrier_id=98, mccmnc_carrier_id=9)
        self.assertTrue(c["mno"])
        self.assertNotIn("mccmnc", c)
        self.assertTrue(self.L(specific_carrier_id=99, carrier_id=98, mccmnc_carrier_id=97)["mccmnc"])
        self.assertTrue(self.L()["mccmnc"])          # unknown carrier id -> mccmnc file

    def test_overlays_override_in_stock_order(self):
        c = self.L(specific_carrier_id=7, carrier_id=7, gid1="AB12")
        self.assertTrue(c["x"])                    # vendor.xml overrides the carrier file
        self.assertFalse(c["vendor"])              # product.xml applied after vendor.xml
        self.assertTrue(self.L(specific_carrier_id=7, carrier_id=7, gid1="AB1")["x"])  # carrier value kept

    def test_device_condition_is_this_phones_device(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, FLIP_DEVICE="Gflip6_ATT"):     # a 4058R: the NA_OM-only values stay out
            self.assertNotIn("dev", self.L(specific_carrier_id=5, carrier_id=6, gid1="AB12", imsi="310999300000000"))

    def test_filters(self):
        import os
        from unittest import mock
        patch = mock.patch.dict(os.environ, FLIP_DEVICE="Gflip6_NA_OM"); patch.start(); self.addCleanup(patch.stop)
        c = self.L(specific_carrier_id=5, carrier_id=6, gid1="AB12", imsi="310999300000000")
        for k in ("base", "gid", "nospn", "imsilow", "cid6", "dev", "named"):
            self.assertTrue(c.get(k), k)
        self.assertNotIn("unknown", c)
        self.assertNotIn("brand", c)
        c = self.L(specific_carrier_id=5, carrier_id=5, gid1="AB123", spn="brand x", imsi="310999700000000")
        self.assertTrue(c.get("brand"))
        for k in ("gid", "nospn", "imsilow", "cid6"):
            self.assertNotIn(k, c)

    def test_no_sim_and_defaults(self):
        self.assertEqual(C.load(None, self.d), {"nosim": True})
        g = C.get_config(ident(specific_carrier_id=7, carrier_id=7), self.d)
        self.assertTrue(g["spec"] and g["dflt"])


class Stock(unittest.TestCase):
    def test_all_stock_files_parse_fast(self):
        t = time.time()
        for p in sorted((C.data_dir() / "assets").iterdir()):
            C.read_config(p, ident())
        self.assertLess(time.time() - t, 5)

    def test_stock_defaults_mtk_wins(self):
        dflt = C.defaults()
        self.assertGreater(len(dflt), 450)
        self.assertTrue(dflt["carrier_volte_available_bool"])          # MTK putDefault overrides AOSP false
        self.assertEqual(dflt["lte_rsrp_thresholds_int_array"], [-128, -118, -108, -98])

    def test_known_resolutions(self):
        vzw = C.get_config(ident(mcc="311", mnc="480", specific_carrier_id=1839, carrier_id=1839,
                                 mccmnc_carrier_id=1839))
        self.assertEqual(vzw["lte_rsrp_thresholds_int_array"], [-115, -105, -95, -85])
        self.assertEqual(vzw["uaProfTagName"], "Profile")
        mvno = C.get_config(ident(mcc="311", mnc="480", specific_carrier_id=2641, carrier_id=2641,
                                  mccmnc_carrier_id=1839))          # no own file -> Verizon's
        self.assertTrue(mvno["enabledTransID"])
        t = time.time()
        boost = C.get_config(ident(mcc="310", mnc="240", gid1="6230", specific_carrier_id=1951,
                                   carrier_id=1951, mccmnc_carrier_id=1))
        self.assertLess(time.time() - t, 0.5)
        self.assertTrue(boost["mtk_key_roaming_bar_guard_bool"])   # stock vendor.xml rule


if __name__ == "__main__":
    unittest.main(verbosity=1)
