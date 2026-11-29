"""usage: python3 -I tools/telephony/mms/test_stock_http.py   (synthetic number only)"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stock_http as S  # noqa: E402

N = "+15550100000"


def d(h):
    return dict(h)


class Headers(unittest.TestCase):
    def test_verizon(self):
        h = d(S.stock_headers("311480", N))
        self.assertEqual(h["X-VzW-MDN"], "15550100000")
        self.assertEqual(h["X-MDN"], "15550100000")
        self.assertEqual(h["Profile"], S.UAPROF["VZW"])
        self.assertEqual(h["User-Agent"], "tcl4058g")
        self.assertNotIn("x-wap-profile", h)

    def test_tmobile_open_default(self):
        h = d(S.stock_headers("310260", N))
        self.assertEqual(h["x-wap-profile"], S.UAPROF_DEFAULT)
        self.assertEqual(h["User-Agent"], "4058G-MMS/2.0")
        self.assertFalse([k for k in h if "MDN" in k.upper() or k in ("X-Reader", "X-MSISDN")])

    def test_regional(self):
        self.assertEqual(d(S.stock_headers("311840", N))["Accept-Encoding"], "gzip")       # Cellcom
        self.assertIn("X-MDN", d(S.stock_headers("311840", N)))
        self.assertEqual(d(S.stock_headers("311450", N))["x-mdn"], "15550100000")          # PTCI
        self.assertIn("X-CS3G-MDN", d(S.stock_headers("311230", N)))                      # C Spire
        self.assertIn("X-MSISDN", d(S.stock_headers("314090", N)))                        # mcc314-mnc90
        self.assertIn("X-MDN", d(S.stock_headers("310130", N)))
        self.assertEqual(d(S.stock_headers("310130", N))["x-wap-profile"], S.UAPROF["CWW"])
        self.assertIn("X-Reader", d(S.stock_headers("312480", N)))

    def test_mdn_format_and_absence(self):
        for raw in ("5550100000", "15550100000", "+15550100000"):
            self.assertEqual(S.mdn(raw), "15550100000")
        for raw in ("", None, "+447700900000", "555010000", "+33123456789"):
            self.assertEqual(S.mdn(raw), "")
        self.assertNotIn("X-VzW-MDN", d(S.stock_headers("311480", "")))

    def test_resource_key(self):
        self.assertEqual(S._res_key("311040"), "31140")
        self.assertEqual(S._res_key("31026"), "31026")
        self.assertEqual(S._res_key("x"), "")
        for op in ("", None, "99999", "23415"):
            self.assertEqual(d(S.stock_headers(op, N))["User-Agent"], "4058G-MMS/2.0")



class EveryFamily(unittest.TestCase):
    """FPMessaging's branches for each family (the same code in each family's own build, read 2026-11-23)."""
    ATT, VZW, TMO = "310410", "311480", "310260"

    def ua(self, dev, op):
        h = dict(S.stock_headers(op, "+15550100100", dev))
        return h["User-Agent"], h.get("x-wap-profile") or h.get("Profile")

    def test_each_family_says_what_its_stock_app_says(self):
        cases = [
            (S.Device("4058G", "4058G", "", "UPEJ"), self.ATT, ("4058G-MMS/2.0", "http://www-ccpp.tcl-ta.com/files/4058g.rdf")),
            (S.Device("4058G", "4058G", "", "UPEJ"), self.VZW, ("tcl4058g", "http://uaprof.vtext.com/tcl/tcl4058g/tcl4058g.xml")),
            (S.Device("4058R", "4058R", "opa", "NH7A"), self.ATT, ("TCL_4058R-MMS/2.0/NH7A", "http://www-ccpp.tcl-ta.com/files/4058r.xml")),
            (S.Device("4058R", "4058C", "", "NH7A"), self.ATT, ("TCL_4058C-MMS/2.0/NH7A", "http://www-ccpp.tcl-ta.com/files/4058c.xml")),
            (S.Device("4058E", "4058E", "", "QK6V"), self.TMO, ("4058E-MMS/2.0", "http://www-ccpp.tcl-ta.com/files/4058e.xml")),
            (S.Device("4058L", "4058L", "", "PJEP"), self.TMO, ("TCL-4058L/Android", "http://www-ccpp.tcl-ta.com/files/4058l.xml")),
            (S.Device("T408DL", "T408D", "", "KEFS"), self.TMO, ("T408DL-MMS/2.0", "http://www-ccpp.tcl-ta.com/files/t408dl.xml")),
            (S.Device("T408DL", "T408D", "", "KEFS"), self.VZW, ("wst408dl", "http://uaprof.vtext.com/alcatel/wst408dl/wst408dl.xml")),
        ]
        for dev, op, want in cases:
            with self.subTest(dev=dev, op=op):
                self.assertEqual(self.ua(dev, op), want)

    def test_reads_the_phone_as_flip_model_published_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "run").mkdir(); (d / "models").mkdir()
            (d / "run/model.env").write_text("MODEL=4058R\nFAMILY=4058R\nVENDOR=overlay\n")
            (d / "models/4058R.props").write_text("# x\nro.build.version.incremental=NH7A\n")
            (d / "cmdline").write_text("console=tty0 androidboot.opset=opb\n")
            self.assertEqual(S.device(d / "run", d / "models", d / "cmdline"), S.Device("4058R", "4058R", "opb", "NH7A"))
            (d / "cmdline").write_text("console=tty0\n")                   # no opset from the lk: the 4058R SKU is AT&T's
            self.assertEqual(S.device(d / "run", d / "models", d / "cmdline").opset, "opa")
            (d / "run/model.env").write_text("MODEL=unknown\nFAMILY=unknown\n")
            self.assertEqual(S.device(d / "run", d / "models", d / "cmdline").family, "4058G")
            self.assertEqual(S.device(d / "none", d / "models", d / "cmdline").family, "4058G")

if __name__ == "__main__":
    unittest.main(verbosity=1)
