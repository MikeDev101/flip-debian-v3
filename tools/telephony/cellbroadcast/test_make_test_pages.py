"""usage: python3 -I tools/telephony/cellbroadcast/test_make_test_pages.py
Checks the synthetic pages at the parser level (independent of presentation policy and preferences)."""
import importlib.machinery
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cb_pdu  # noqa: E402
import cell_broadcast  # noqa: E402

maker = importlib.machinery.SourceFileLoader("make_test_pages", str(HERE / "make-test-pages.py")).load_module()
CONFIG = cell_broadcast.for_network(cell_broadcast.load(), "311", "480")


def decode(pages):
    """Pages as stored on disk -> messages, with the stock duplicate rule."""
    assembler, dedup, out = cb_pdu.Assembler(), cb_pdu.Dedup(), []
    for page in pages:
        message = assembler.add(bytes(page), "311480")
        if message is not None and not dedup.seen(message, "311480"):
            out.append(message)
    return out


class Fixtures(unittest.TestCase):
    def test_every_category_scenario_yields_its_category_and_marked_text(self):
        expected = {"presidential": "cmas_presidential_alerts", "extreme": "cmas_alert_extreme",
                    "severe": "cmas_alerts_severe", "amber": "cmas_amber_alerts",
                    "public-safety": "public_safety_messages", "monthly-test": "required_monthly_test",
                    "spanish": "cmas_presidential_alerts"}
        for name, category in expected.items():
            messages = decode(maker.SCENARIOS[name]())
            self.assertEqual([cb_pdu.category(m["msg_id"], CONFIG) for m in messages], [category], name)
            self.assertTrue(messages[0]["text"].startswith("TEST"), name)
        self.assertEqual(decode(maker.SCENARIOS["spanish"]())[0]["language"], "es")
        self.assertEqual(decode(maker.SCENARIOS["presidential"]())[0]["language"], "en")

    def test_long_duplicate_update_and_malformed(self):
        long = decode(maker.SCENARIOS["long"]())
        self.assertEqual(len(long), 1)
        self.assertTrue(long[0]["text"].startswith("TEST extreme alert in three pages."))
        self.assertTrue(long[0]["text"].endswith("End of test."))
        self.assertEqual(len(decode(maker.SCENARIOS["duplicate"]())), 1)
        self.assertEqual([m["text"][:22] for m in decode(maker.SCENARIOS["update"]())],
                         ["TEST severe alert, fir", "TEST severe alert, upd"])
        self.assertEqual(decode(maker.SCENARIOS["malformed"]()), [])

    def test_etws_and_unicode(self):
        etws = decode(maker.SCENARIOS["etws-earthquake"]())
        self.assertEqual((etws[0].get("etws_primary"), etws[0]["warning_type"]), (True, "earthquake"))
        self.assertEqual(cb_pdu.category(etws[0]["msg_id"], CONFIG), "etws_alerts")
        hebrew = decode(maker.SCENARIOS["hebrew"]())
        self.assertIn("בדיקה", hebrew[0]["text"])
        self.assertEqual(hebrew[0]["language"], "he")

    def test_repeating_a_scenario_is_a_new_alert(self):
        first = decode(maker.SCENARIOS["extreme"]())[0]["serial"]
        seen = {first}
        for _ in range(5):
            seen.add(decode(maker.SCENARIOS["extreme"]())[0]["serial"])
        self.assertGreater(len(seen), 1)

    def test_files_are_private_spool_format_and_real_history_is_refused(self):
        with self.assertRaises(SystemExit):
            maker.write("/var/lib/flip/alerts", maker.SCENARIOS["presidential"]())
        with tempfile.TemporaryDirectory(prefix="flip-alert-fixtures-") as directory:
            pages = maker.SCENARIOS["long"]()
            names = maker.write(Path(directory) / "alerts", pages)
            self.assertEqual(len(set(names)), 3)
            for name, page in zip(names, pages):
                path = Path(directory) / "alerts" / name
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertTrue(name.endswith(".cb"))
                self.assertEqual(bytes.fromhex(path.read_text().strip()), bytes(page))


if __name__ == "__main__":
    unittest.main()
