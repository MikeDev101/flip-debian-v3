"""AT+FLIPSS forwarding queries only for the reasons the stock RIL queries (0-3), and a refusal carries the stock
RIL's own error number. The stock libmtk-ril refuses a QUERY_CALL_FORWARD_STATUS for reason 4 (all) or 5 (all
conditional) itself, with INTERNAL_ERR (38) and no AT command ("CF_ALL & CF_ALLCOND cannot be used in QUERY",
RmcSuppServRequestBaseHandler::requestCallForwardOperation); the adapter must refuse those before the radio, and its
fake refusal must be the 38 the handset returned, not 3 (PASSWORD_INCORRECT in this RIL). README.md has the trace.

Runs the call-settings host suite of a tree with these checks added:
    FLIP_TREE=<tree> python3 -I tools/telephony/ss-internal-error/test_ss_query_reasons.py
FLIP_TREE defaults to this repository."""
import os
from pathlib import Path
import sys
import unittest

TREE = Path(os.environ.get("FLIP_TREE", Path(__file__).resolve().parents[3])).resolve()
sys.path.insert(0, str(TREE / "tools/telephony/call-settings"))
import test_rild_ss as base  # noqa: E402  the suite's own harness (build, socket, events), from the tree under test

assert base.ROOT == TREE, (base.ROOT, TREE)


class QueryReasons(base.CallSettings):
    def test_all_and_all_conditional_are_not_queried(self):
        self.start()
        for reason in (4, 5):
            self.assertEqual(self.request(f"AT+FLIPSS=cf?{reason}"), "ERROR invalid call setting request\n")
        self.assertNotIn("TEST ss 33", self.events())
        for reason in range(4):                         # the four Settings reads still reach request 33
            self.assertTrue(self.request(f"AT+FLIPSS=cf?{reason}").endswith("OK\n"))
            self.assertIn(f"TEST ss 33 status=2 reason={reason} class=1", self.events())

    def test_a_refusal_is_the_stock_internal_error(self):
        self.start(FLIP_TEST_SS="refuse")
        for command in ("cw?", "clir?", "cf?0"):
            self.assertEqual(self.request("AT+FLIPSS=" + command), "ERROR ss 38\n", command)


if __name__ == "__main__":
    unittest.main()
