"""Integration test of the stock receive path in mms_store.download + mms_net headers (synthetic data)."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run after applying 0001
sys.path.insert(1, str(Path(__file__).resolve().parents[4] / "build/rootfs-overlay/usr/local/lib/flip"))  # sqlite_durable
ATOMIC = Path(__file__).resolve().parents[4] / "tools/platform/atomic-file"
sys.path.insert(0, str(ATOMIC))
import flip_atomic
from native_test_support import component_environment
import carrier_rules, stock_http, mms_store, mms_pdu as P, mms_net

def setUpModule():
    component = component_environment(flip_atomic, ATOMIC)
    component.__enter__()
    unittest.addModuleCleanup(component.__exit__, None, None, None)

class FakeConn:
    log = []
    def __init__(self, *a, **k): pass
    def request(self, method, target, body=None, headers=None): FakeConn.log.append((method, target, dict(headers)))
    def getresponse(self):
        class R:
            status = 200
            def getheader(self, k, d=None): return d
            def read(self, n=-1): return b""
        return R()
    def close(self): pass

class T(unittest.TestCase):
    def test_verizon_headers_and_close(self):
        cfg = dict(mmsc="http://mmsc.example.test/", mmsproxy="", mmsport="80",
                   stockHeaders=stock_http.stock_headers("311480", "+15550100000"),
                   extraHeaders={"X-VzW-MDN": "15550100000", "x-up-calling-line-id": "15550100000"},
                   closeConnection=True)
        FakeConn.log.clear()
        try:
            mms_net.exchange(None, cfg, "GET", "http://mms.example.test/get?id=T1", resolver=lambda h: ["192.0.2.1"],
                             connection=FakeConn())
        except Exception:
            pass
        method, target, h = FakeConn.log[0]
        low = {k.lower(): v for k, v in h.items()}
        self.assertEqual(low["user-agent"], "tcl4058g")
        self.assertEqual(low["profile"], stock_http.UAPROF["VZW"])
        self.assertEqual(low["x-mdn"], "15550100000")
        self.assertEqual(low["connection"], "close")
        self.assertEqual(sum(1 for k in h if k.lower() == "x-vzw-mdn"), 1)   # no duplicate header
        self.assertNotIn("x-wap-profile", low)

    def test_urls(self):
        r = carrier_rules.for_carrier(carrier_rules.load(), None, "311480")
        self.assertEqual(carrier_rules.retrieval_url("http://h/x?id=", "T9", r), "http://h/x?id=T9")
        self.assertEqual(carrier_rules.report_url("http://mmsc/", "http://h/x?id=T9", r), "http://h/x?id=T9")

if __name__ == "__main__":
    unittest.main(verbosity=1)
