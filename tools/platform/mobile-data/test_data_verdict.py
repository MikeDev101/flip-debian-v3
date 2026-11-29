#!/usr/bin/env python3
"""flip-data keeps the network's last refusal per role and SIM/carrier selection, shared by every caller: after
airplane mode the modem refuses locally (CAUSE FFFF, or none), and "no data plan" (ESM #33) must still be said, by
the hotspot as by Settings (found on the phone 2026-11-19)."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class Verdict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        os.environ["FLIP_ETC"] = str(root); os.environ["FLIP_DATA_VERDICT"] = str(root / "verdict.json")
        self.addCleanup(os.environ.pop, "FLIP_ETC"); self.addCleanup(os.environ.pop, "FLIP_DATA_VERDICT")
        sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
        spec = importlib.util.spec_from_file_location("data_connection_verdict",
                                                      ROOT / "build/rootfs-overlay/usr/local/lib/flip/data_connection.py")
        self.d = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.d)
        self.carrier = root / "carrier.json"; self.carrier.write_text('{"sim_fingerprint": "a"}')

    def failure(self, cause):
        return self.d.DataCallFailure(cause, -1, cause if cause is not None else 65535)

    def test_a_local_refusal_after_33_is_still_no_plan(self):
        self.assertFalse(self.d.refused_for_plan("default", self.failure(65535)))     # nothing known yet
        self.d.note_refusal("default", 33)
        self.assertTrue(self.d.refused_for_plan("default", self.failure(33)))
        self.d.note_refusal("default", 65535)                                       # local: does not replace it
        self.assertTrue(self.d.refused_for_plan("default", self.failure(65535)))
        self.assertTrue(self.d.refused_for_plan("default", self.failure(None)))
        self.assertFalse(self.d.refused_for_plan("dun", self.failure(65535)))         # per role

    def test_another_sim_another_cause_or_a_success_forgets_it(self):
        self.d.note_refusal("default", 33)
        self.carrier.write_text('{"sim_fingerprint": "b"}')                         # another SIM
        self.assertFalse(self.d.refused_for_plan("default", self.failure(65535)))
        self.carrier.write_text('{"sim_fingerprint": "a"}')
        self.assertTrue(self.d.refused_for_plan("default", self.failure(65535)))
        self.d.note_refusal("default", 27)                                          # the network said otherwise
        self.assertFalse(self.d.refused_for_plan("default", self.failure(65535)))
        self.d.note_refusal("default", 33); self.d.note_refusal("default", 0)        # then accepted
        self.assertFalse(self.d.refused_for_plan("default", self.failure(65535)))
        self.assertFalse(self.d.refused_for_plan("default", self.failure(27)))        # a network cause is its own

    def test_unreadable_state_is_no_verdict_and_never_fails_the_call(self):
        Path(os.environ["FLIP_DATA_VERDICT"]).write_text("{broken")
        self.assertFalse(self.d.refused_for_plan("default", self.failure(65535)))
        self.d.note_refusal("default", 33)                                          # rewritten whole
        self.assertTrue(self.d.refused_for_plan("default", self.failure(65535)))
        os.environ["FLIP_DATA_VERDICT"] = "/proc/forbidden/verdict.json"
        self.d.VERDICT = Path(os.environ["FLIP_DATA_VERDICT"])
        self.d.note_refusal("default", 33)                                          # cannot write: no exception


    def test_connect_answers_with_the_effective_cause(self):
        """flip-mobiled's attempt: its answer carries the kept #33 after a local refusal, so it needs no copy."""
        from unittest import mock
        self.d.note_refusal("default", 33)
        with mock.patch.object(self.d, "up", side_effect=self.failure(65535)):
            self.assertTrue(self.d.connect(0).endswith(" 33"))                      # FFFF: the kept #33
        with mock.patch.object(self.d, "up", side_effect=RuntimeError("Mobile network request failed")):
            self.assertTrue(self.d.connect(0).endswith(" 33"))                      # no cause at all: the same
        with mock.patch.object(self.d, "up", side_effect=self.failure(27)):
            self.assertTrue(self.d.connect(0).endswith(" 27"))                      # the network's own answer
        self.carrier.write_text('{"sim_fingerprint": "b"}')
        with mock.patch.object(self.d, "up", side_effect=self.failure(65535)):
            self.assertTrue(self.d.connect(0).endswith(" 65535"))                   # another SIM: nothing kept


if __name__ == "__main__":
    unittest.main()
