"""Synthetic alert history, acknowledgement and mandatory-channel checks."""
import errno
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import alert_ui
import cell_broadcast


class AlertUI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.rows = [dict(received=1700000000+i, serial=i, msg_id=4371, language='en',
                          category='cmas_alert_extreme', text=f'Test warning {i}', read=False) for i in range(2)]
        self.save()

    def tearDown(self):
        self.temp.cleanup()

    def save(self):
        (self.root/'alerts.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in self.rows))

    def test_acknowledge_only_target_and_id_survives_restart(self):
        key = alert_ui.identifier(self.rows[0])
        alert_ui.acknowledge(self.root, key)
        rows = alert_ui.history(self.root)
        self.assertEqual([row['read'] for row in rows], [True, False])
        self.assertEqual(alert_ui.identifier(rows[0]), key)
        alert_ui.acknowledge(self.root, key)
        self.assertEqual(len(alert_ui.history(self.root)), 2)
        self.assertEqual((self.root/'alerts.jsonl').stat().st_mode & 0o777, 0o660)

    def test_acknowledge_failure_does_not_lose_warning(self):
        before = (self.root/'alerts.jsonl').read_bytes()
        with mock.patch('os.write', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(OSError):
                alert_ui.acknowledge(self.root, alert_ui.identifier(self.rows[0]))
        self.assertEqual((self.root/'alerts.jsonl').read_bytes(), before)

    def test_ack_all_keeps_history_and_dedup(self):
        (self.root/'seen.json').write_text('untouched')
        alert_ui.acknowledge(self.root, 'all')
        self.assertTrue(all(row['read'] for row in alert_ui.history(self.root)))
        self.assertEqual(len(alert_ui.history(self.root)), 2)
        self.assertEqual((self.root/'seen.json').read_text(), 'untouched')

    def test_delete_one_and_all_keep_dedup_and_fail_cleanly(self):
        (self.root/'seen.json').write_text('untouched')
        first = alert_ui.identifier(self.rows[0])
        alert_ui.delete(self.root, first)
        self.assertEqual([row['serial'] for row in alert_ui.history(self.root)], [1])
        with self.assertRaises(ValueError):
            alert_ui.delete(self.root, first)                         # gone: said, nothing rewritten
        before = (self.root/'alerts.jsonl').read_bytes()
        with mock.patch('os.replace', side_effect=OSError(errno.EIO, 'publish failed')):   # empty: no write to fail
            with self.assertRaises(OSError):
                alert_ui.delete(self.root, 'all')
        self.assertEqual((self.root/'alerts.jsonl').read_bytes(), before)
        alert_ui.delete(self.root, 'all')
        self.assertEqual(alert_ui.history(self.root), [])
        self.assertEqual((self.root/'seen.json').read_text(), 'untouched')   # a deleted alert is still a duplicate
        self.assertEqual((self.root/'alerts.jsonl').stat().st_mode & 0o777, 0o660)

    def test_unknown_id_and_invalid_history_fail_without_rewriting(self):
        with self.assertRaises(ValueError):
            alert_ui.acknowledge(self.root, '0'*64)
        (self.root/'alerts.jsonl').write_text('{broken')
        with self.assertRaises(ValueError):
            alert_ui.acknowledge(self.root, 'all')
        self.assertEqual((self.root/'alerts.jsonl').read_text(), '{broken')

    def test_channels_remain_mandatory_when_master_is_off(self):
        (self.root/'alert_master').write_text('0')
        cfg = cell_broadcast.for_network(cell_broadcast.load(), '311', '480')
        ranges = cell_broadcast.enabled_ranges(cfg, alert_ui.preferences(self.root))
        enabled = lambda mid: any(a <= mid <= b for a, b in ranges)
        self.assertTrue(enabled(4370))
        self.assertTrue(enabled(4383))
        self.assertFalse(enabled(4371))

    def test_severe_depends_on_extreme_and_tests_default_off(self):
        (self.root/'alert_extreme').write_text('0')
        prefs = alert_ui.preferences(self.root)
        self.assertFalse(prefs['enable_cmas_severe_threat_alerts'])
        self.assertFalse(prefs['enable_test_alerts'])
        self.assertFalse(prefs['enable_state_local_test_alerts'])

    def test_network_change_uses_saved_switches(self):
        (self.root/'carrier.json').write_text('{"operator":"311480"}')
        (self.root/'alert_master').write_text('0')
        runtime = self.root/'runtime'
        alert_ui.configure(self.root, runtime, activate=False)
        spans = [tuple(map(int, row.split())) for row in (runtime/'cb-channels').read_text().splitlines()]
        cfg = cell_broadcast.for_network(cell_broadcast.load(), '311', '480')
        self.assertEqual(spans, cell_broadcast.enabled_ranges(cfg, alert_ui.preferences(self.root)))
        self.assertEqual((runtime/'cb-channels').stat().st_mode & 0o777, 0o660)

    def test_disabled_test_and_geofence_pages_are_never_user_text(self):
        cfg = cell_broadcast.for_network(cell_broadcast.load(), '311', '480')
        prefs = alert_ui.preferences(self.root)
        for mid in (4380, 4381, 4382, 4398, 4400, 1234):
            self.assertFalse(alert_ui.should_present(cfg, dict(msg_id=mid, language='en'), prefs))
        self.assertTrue(alert_ui.should_present(cfg, dict(msg_id=4371, language='en'), prefs))

    def test_additional_language_filter_and_mandatory_national(self):
        cfg = cell_broadcast.for_network(cell_broadcast.load(), '311', '480')
        prefs = alert_ui.preferences(self.root)
        self.assertFalse(alert_ui.should_present(cfg, dict(msg_id=4384, language='es'), prefs))
        self.assertTrue(alert_ui.should_present(cfg, dict(msg_id=4384, language='en'), prefs))
        prefs['enable_alerts_master_toggle'] = False
        self.assertTrue(alert_ui.should_present(cfg, dict(msg_id=4370, language='en'), prefs))
        self.assertFalse(alert_ui.should_present(cfg, dict(msg_id=4371, language='en'), prefs))


if __name__ == '__main__':
    unittest.main()
