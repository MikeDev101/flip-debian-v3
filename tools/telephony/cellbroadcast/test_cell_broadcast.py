"""usage: python3 -I tools/telephony/cellbroadcast/test_cell_broadcast.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cell_broadcast as C  # noqa: E402

T = C.load()


def covers(ranges, ch):
    return any(a <= ch <= b for a, b in ranges)


class Channels(unittest.TestCase):
    def test_us_defaults(self):
        r = C.enabled_ranges(C.for_network(T, "311", "480"))
        for ch in (0x1112, 0x1113, 0x1115, 0x111B, 0x111F, 0x112C, 0x1130):   # presidential..AMBER, Spanish, safety, geo
            self.assertTrue(covers(r, ch), hex(ch))
        for ch in (0x111C, 0x111D, 0x112E):                                      # monthly test, exercise, state test
            self.assertFalse(covers(r, ch), hex(ch))
        self.assertFalse(covers(r, 0x1000))                                      # CDMA ranges not sent to GSM config

    def test_user_prefs_and_presidential_always_on(self):
        cfg = C.for_network(T, "310", "260")
        r = C.enabled_ranges(cfg, {"enable_cmas_amber_alerts": False, "enable_test_alerts": True})
        self.assertFalse(covers(r, 0x111B))
        self.assertTrue(covers(r, 0x111C))
        r = C.enabled_ranges(cfg, {"enable_alerts_master_toggle": False})
        self.assertTrue(covers(r, 0x1112) and not covers(r, 0x1113))

    def test_country_overlays(self):
        il = C.enabled_ranges(C.for_network(T, "425", "01"))
        self.assertTrue(covers(il, 0x397) and covers(il, 0x1112))              # Israel 919..922
        jp = C.for_network(T, "440", "10")
        self.assertTrue(covers(C.enabled_ranges(jp), 0x1100))                   # ETWS
        de = C.enabled_ranges(C.for_network(T, "262", "01"))                    # no overlay: 3GPP default
        self.assertTrue(covers(de, 0x1112) and covers(de, 0x1113))

    def test_every_network_sane(self):
        for key in list(T["by_mcc"]) + list(T["by_mccmnc"]) + ["99999"]:
            r = C.enabled_ranges(C.for_network(T, key[:3], key[3:]))
            self.assertTrue(r, key)
            self.assertTrue(all(0 <= a <= b <= 0xFFFF for a, b in r), key)
            self.assertTrue(all(r[i][1] + 1 < r[i + 1][0] for i in range(len(r) - 1)), key)  # merged


class ModemChannelSyntax(unittest.TestCase):
    def test_stock_and_3gpp_replies(self):
        self.assertEqual(C.parse_channels('+CSCB: 0,"4356,4400","0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,32,33,34,35,36,15",1'),
                         [(4356, 4356), (4400, 4400)])
        self.assertEqual(C.parse_channels('+ECSCBCFG: "4352-4354,4356,4370-4379,4380","0-3"'),
                         [(4352, 4354), (4356, 4356), (4370, 4380)])
        self.assertEqual(C.parse_channels("919-922, 4370"), [(919, 922), (4370, 4370)])
        self.assertEqual(C.parse_channels('+CSCB: 1,"4370-4379",""'), [])      # mode 1 lists what is rejected
        self.assertEqual(C.parse_channels('+CSCB: 0,"",""'), [])
        for bad in ('+CSCB: 2,"1",""', "+CSCB: 0,4370", "12-", "a-b", "9-3", "70000", '+ECSCBCFG: 4370'):
            with self.assertRaises(ValueError, msg=bad):
                C.parse_channels(bad)

    def test_format_round_trip_and_missing(self):
        wanted = C.enabled_ranges(C.for_network(C.load(), "311", "480"))
        self.assertEqual(C.format_channels(wanted), "4352-4354,4356,4370-4379,4383-4392,4396-4397,4400")
        self.assertEqual(C.parse_channels(C.format_channels(wanted)), wanted)
        enabled = C.parse_channels('+CSCB: 0,"4356,4400","0",1')                # the modem default seen on the phone
        self.assertEqual(C.format_channels(C.missing_channels(wanted, enabled)),
                         "4352-4354,4370-4379,4383-4392,4396-4397")
        self.assertEqual(C.missing_channels(wanted, wanted), [])
        self.assertEqual(C.missing_channels([(10, 20)], [(12, 14), (18, 30)]), [(10, 11), (15, 17)])
        self.assertEqual(C.missing_channels([(10, 20)], []), [(10, 20)])


if __name__ == "__main__":
    unittest.main(verbosity=1)
