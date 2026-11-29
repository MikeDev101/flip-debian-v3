"""usage: python3 -I tools/telephony/cellbroadcast/test_alerts.py   (synthetic broadcasts only)"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import alerts  # noqa: E402
from test_cb_pdu import fill7, gsm_page  # noqa: E402


class Alerts(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-alerts-")
        self.root = Path(self.directory.name) / "alerts"
        self.root.mkdir()
        self.carrier = Path(self.directory.name) / "carrier.json"
        self.carrier.write_text(json.dumps(dict(operator="311480")))
        self.count = 0

    def tearDown(self):
        self.directory.cleanup()

    def page(self, pdu, age=0):
        self.count += 1
        path = self.root / f"1000-{self.count:04d}-0.cb"
        path.write_text(bytes(pdu).hex().upper() + "\n")
        if age:
            os.utime(path, (path.stat().st_atime, path.stat().st_mtime - age))

    def run_once(self):
        return alerts.process(self.root, self.carrier)

    def test_single_page_alert_is_stored_once_with_its_category(self):
        self.page(gsm_page(0x4010, 4370, 0x01, 1, 1, fill7("Presidential test alert")))
        new = self.run_once()
        self.assertEqual([(a["category"], a["text"], a["read"]) for a in new],
                         [("cmas_presidential_alerts", "Presidential test alert", False)])
        self.assertEqual(list(self.root.glob("*.cb")), [])
        self.page(gsm_page(0x4010, 4370, 0x01, 1, 1, fill7("Presidential test alert")))     # rebroadcast
        self.assertEqual(self.run_once(), [])
        self.assertEqual(len((self.root / "alerts.jsonl").read_text().splitlines()), 1)
        self.page(gsm_page(0x4011, 4370, 0x01, 1, 1, fill7("Updated")))                      # update number changed
        self.assertEqual([a["text"] for a in self.run_once()], ["Updated"])

    def test_multipage_waits_for_all_pages_across_invocations(self):
        self.page(gsm_page(0x4020, 4371, 0x01, 2, 2, fill7("second half")))
        self.assertEqual(self.run_once(), [])
        self.assertEqual(len(list(self.root.glob("*.cb"))), 1)          # kept for the next page
        self.page(gsm_page(0x4020, 4371, 0x01, 1, 2, fill7("first half, ")))
        new = self.run_once()
        self.assertEqual([a["text"] for a in new], ["first half, second half"])
        self.assertEqual(list(self.root.glob("*.cb")), [])

    def test_stale_incomplete_and_malformed_pages_are_dropped(self):
        self.page(gsm_page(0x4030, 4372, 0x01, 1, 3, fill7("never completed")), age=2 * 3600)
        self.page(b"\x01\x02")
        (self.root / "1000-9999-0.cb").write_text("not hex\n")
        self.assertEqual(self.run_once(), [])
        self.assertEqual(list(self.root.glob("*.cb")), [])
        self.assertFalse((self.root / "alerts.jsonl").exists())

    def test_history_is_bounded_private_and_survives_bad_state(self):
        (self.root / "seen.json").write_text("{broken")
        for i in range(3):
            self.page(gsm_page(0x4100 + (i << 4), 4373, 0x01, 1, 1, fill7(f"alert {i}")))
        self.assertEqual(len(self.run_once()), 3)
        self.assertEqual((self.root / "alerts.jsonl").stat().st_mode & 0o777, 0o660)   # shared with the GUI (group radio)
        text = (self.root / "alerts.jsonl").read_text()
        self.assertNotIn("311480", text)                                 # no network identity in the history
        old = alerts.HISTORY_MAX
        alerts.HISTORY_MAX = 2
        try:
            self.page(gsm_page(0x4200, 4373, 0x01, 1, 1, fill7("alert 3")))
            self.run_once()
        finally:
            alerts.HISTORY_MAX = old
        self.assertEqual([json.loads(l)["text"] for l in (self.root / "alerts.jsonl").read_text().splitlines()],
                         ["alert 2", "alert 3"])

    def state(self):
        return (sorted(p.name for p in self.root.glob("*.cb")),
                (self.root / "alerts.jsonl").read_text() if (self.root / "alerts.jsonl").exists() else None,
                (self.root / "seen.json").read_text() if (self.root / "seen.json").exists() else None,
                sorted(p.name for p in self.root.iterdir() if p.name.startswith(".")))

    def test_short_writes_are_completed(self):
        self.page(gsm_page(0x4400, 4370, 0x01, 1, 1, fill7("written three bytes at a time")))
        real = os.write
        with mock.patch("os.write", lambda fd, data: real(fd, bytes(data[:3]))):
            self.assertEqual(len(self.run_once()), 1)
        self.assertEqual(json.loads((self.root / "alerts.jsonl").read_text())["text"], "written three bytes at a time")
        self.assertEqual(self.state()[0], [])

    def test_storage_failures_discard_nothing_and_retry_cleanly(self):
        self.page(gsm_page(0x4500, 4370, 0x01, 1, 1, fill7("earlier alert")))
        self.run_once()
        self.page(gsm_page(0x4510, 4370, 0x01, 1, 1, fill7("alert during a full disk")))
        before = self.state()
        failures = {
            "no space": mock.patch("os.write", side_effect=OSError(28, "No space left on device")),
            "zero-length write": mock.patch("os.write", return_value=0),
            "fsync": mock.patch("os.fsync", side_effect=OSError(5, "Input/output error")),
            "rename": mock.patch("os.replace", side_effect=OSError(30, "Read-only file system")),
        }
        for name, failure in failures.items():
            with failure, self.assertRaises(OSError, msg=name):
                self.run_once()
            self.assertEqual(self.state(), before, name)            # pages, history, duplicate state, no litter
        self.assertEqual([a["text"] for a in self.run_once()], ["alert during a full disk"])
        self.assertEqual(self.state()[0], [])
        self.assertEqual(len((self.root / "alerts.jsonl").read_text().splitlines()), 2)

    def test_lost_duplicate_state_cannot_duplicate_a_stored_alert(self):
        self.page(gsm_page(0x4600, 4370, 0x01, 1, 1, fill7("stored once")))
        real = alerts._atomic

        def fail_on_seen(path, text):
            if path.name == "seen.json":
                raise OSError(28, "No space left on device")
            real(path, text)
        with mock.patch.object(alerts, "_atomic", fail_on_seen), self.assertRaises(OSError):
            self.run_once()
        self.assertEqual(len((self.root / "alerts.jsonl").read_text().splitlines()), 1)   # history made it
        self.assertEqual(len(self.state()[0]), 1)                                          # page kept
        self.assertEqual(self.run_once(), [])                                              # retried: no duplicate
        self.assertEqual(len((self.root / "alerts.jsonl").read_text().splitlines()), 1)
        self.assertEqual(self.state()[0], [])

    def test_directory_is_synced_after_each_replace(self):
        self.page(gsm_page(0x4700, 4370, 0x01, 1, 1, fill7("durable")))
        synced, real = [], os.fsync

        def record(fd):
            synced.append(os.path.isdir(f"/proc/self/fd/{fd}"))
            real(fd)
        with mock.patch("os.fsync", record):
            self.run_once()
        self.assertEqual(synced, [False, True, False, True])       # history file, its directory, state file, directory

    # ---- ages must not be read off the system clock: it is set while alerts arrive, and can move either way ----
    Y2010, Y2026 = 1262304000.0, 1794859445.0
    ALERT = dict(serial=0x4800, msg=4370)

    def at(self, wall, boot, uptime):
        """One processing pass at this calendar time, in this boot, at this boot-time clock."""
        for path in self.root.glob("*.cb"):                              # pages written by self.page() arrive "now"
            if path.name not in getattr(self, "aged", set()):
                os.utime(path, (wall, wall)); self.aged = getattr(self, "aged", set()) | {path.name}
        return alerts.process(self.root, self.carrier, clock=(wall, boot, uptime))

    def broadcast(self, text="Flood warning", serial=0x4800):
        self.page(gsm_page(serial, 4370, 0x01, 1, 1, fill7(text)))

    def test_alert_received_before_the_clock_is_set_is_not_shown_again_after_the_jump(self):
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2010 + 40, "boot-a", 40)), 1)       # clock still 2010
        self.broadcast()                                                       # network re-broadcast 3 min later,
        self.assertEqual(self.at(self.Y2026, "boot-a", 220), [])               # after the clock jumped 16 years
        self.assertEqual(len((self.root / "alerts.jsonl").read_text().splitlines()), 1)

    def test_clock_moved_backwards_does_not_make_an_entry_immortal(self):
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026 + 7200, "boot-a", 100)), 1)    # clock two hours fast
        self.broadcast()
        self.assertEqual(self.at(self.Y2026, "boot-a", 160), [])               # corrected backwards: still a duplicate
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026 + 80000, "boot-a", 100 + 86400 + 60)), 1)   # 24 h really passed: new again

    def test_same_boot_expiry_is_exactly_24_hours_of_boot_time_including_suspend(self):
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026, "boot-a", 1000)), 1)
        self.broadcast()
        self.assertEqual(self.at(self.Y2026 + 5, "boot-a", 1000 + 86400 - 5), [])           # boot-time 23:59:55, calendar says 5 s
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026 + 6, "boot-a", 1000 + 86400 + 5)), 1)       # boot-time passed 24 h

    def test_after_a_reboot_a_plausible_calendar_age_is_used(self):
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026, "boot-a", 500)), 1)
        self.broadcast()
        self.assertEqual(self.at(self.Y2026 + 3600, "boot-b", 30), [])         # one hour later by the calendar
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2026 + 90000, "boot-c", 30)), 1)    # 25 hours later

    def test_after_a_reboot_an_untrustworthy_age_shows_the_alert_rather_than_hiding_it(self):
        self.broadcast("stored while the clock was unset")
        self.assertEqual(len(self.at(self.Y2010 + 50, "boot-a", 50)), 1)
        self.broadcast("stored while the clock was unset")
        self.assertEqual(len(self.at(self.Y2026, "boot-b", 20)), 1)            # previous boot, time unknown: show
        self.broadcast("clock later found to be ahead", serial=0x4810)
        self.assertEqual(len(self.at(self.Y2026 + 500000, "boot-c", 20)), 1)
        self.broadcast("clock later found to be ahead", serial=0x4810)
        self.assertEqual(len(self.at(self.Y2026, "boot-d", 20)), 1)            # stored "in the future": show

    def test_a_multipage_alert_spanning_the_clock_jump_is_assembled_not_dropped(self):
        self.page(gsm_page(0x4820, 4371, 0x01, 1, 2, fill7("first half, ")))
        self.assertEqual(self.at(self.Y2010 + 30, "boot-a", 30), [])
        self.assertEqual(len(list(self.root.glob("*.cb"))), 1)
        self.page(gsm_page(0x4820, 4371, 0x01, 2, 2, fill7("second half")))
        new = self.at(self.Y2026, "boot-a", 35)                                # 5 s later; the clock jumped in between
        self.assertEqual([a["text"] for a in new], ["first half, second half"])
        self.assertEqual(list(self.root.glob("*.cb")), [])
        self.assertEqual(json.loads((self.root / "pages.json").read_text()), {})

    def test_an_incomplete_alert_expires_after_one_hour_of_boot_time_whatever_the_clock_says(self):
        self.page(gsm_page(0x4830, 4371, 0x01, 1, 2, fill7("never completed")))
        self.assertEqual(self.at(self.Y2026, "boot-a", 100), [])
        self.assertEqual(self.at(self.Y2026 + 999999, "boot-a", 100 + 3500), [])            # calendar jumped: kept
        self.assertEqual(len(list(self.root.glob("*.cb"))), 1)
        self.assertEqual(self.at(self.Y2010, "boot-a", 100 + 3500), [])                     # calendar reversed: kept
        self.assertEqual(len(list(self.root.glob("*.cb"))), 1)
        self.assertEqual(self.at(self.Y2026, "boot-a", 100 + 3700), [])                     # an hour of boot time
        self.assertEqual(list(self.root.glob("*.cb")), [])

    def test_a_waiting_page_survives_a_reboot_and_its_hour_starts_again(self):
        self.page(gsm_page(0x4840, 4371, 0x01, 1, 2, fill7("before reboot, ")))
        self.assertEqual(self.at(self.Y2010 + 20, "boot-a", 20), [])                        # clock unset in that boot
        self.assertEqual(self.at(self.Y2026, "boot-b", 15), [])                             # age unknown: kept
        self.assertEqual(len(list(self.root.glob("*.cb"))), 1)
        self.page(gsm_page(0x4840, 4371, 0x01, 2, 2, fill7("after reboot")))
        self.assertEqual([a["text"] for a in self.at(self.Y2026 + 60, "boot-b", 75)], ["before reboot, after reboot"])

    def test_state_written_before_boots_were_recorded_is_still_understood(self):
        (self.root / "seen.json").write_text(json.dumps([[0x4800, 4370, "311480", -1, -1, self.Y2026 - 600]]))
        self.broadcast()
        self.assertEqual(self.at(self.Y2026, "boot-a", 50), [])                # ten minutes old by a plausible calendar
        (self.root / "seen.json").write_text(json.dumps([[0x4850, 4370, "311480", -1, -1, self.Y2010], "junk", [1, 2]]))
        self.broadcast("old state from an unset clock", serial=0x4850)
        self.assertEqual(len(self.at(self.Y2026, "boot-a", 60)), 1)

    def test_lost_duplicate_state_is_rebuilt_from_the_history_across_a_clock_jump(self):
        self.broadcast()
        self.assertEqual(len(self.at(self.Y2010 + 40, "boot-a", 40)), 1)
        (self.root / "seen.json").unlink()                                     # the state file was never saved
        self.broadcast()
        self.assertEqual(self.at(self.Y2026, "boot-a", 100), [])               # the history line carries the boot stamp

    def test_unknown_network_still_stores_the_alert(self):
        self.carrier.unlink()
        self.page(gsm_page(0x4300, 4370, 0x01, 1, 1, fill7("no carrier file")))
        self.assertEqual([a["category"] for a in self.run_once()], ["cmas_presidential_alerts"])


if __name__ == "__main__":
    unittest.main()
