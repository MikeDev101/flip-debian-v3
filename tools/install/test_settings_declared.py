#!/usr/bin/python3 -B
"""Every settings file the interface can write under /etc/flip is declared by a `state` line of the install
manifest. The drift audit (tools/acceptance/phone-drift) calls an undeclared file on the phone "unknown", i.e. not
reproducible from a from-scratch build: 2026-11-20 it found /etc/flip/menu, lock_notifications and lock_sensitive,
written by features whose commits had not declared them. This test fails at that commit instead."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "build/gui"


def declared():
    patterns = []
    for line in (ROOT / "tools/install/manifest.txt").read_text().splitlines():
        if line.startswith("state "):
            patterns.append(re.compile(line.split()[1]))
    return patterns


def written():
    """Settings names the interface's sources write: rows bound to a key in settings.c, settings_write_* calls with
    a literal name, and literal /etc/flip paths."""
    names = set()
    for source in sorted(GUI.glob("*.c")):
        text = source.read_text(errors="replace")
        names.update(re.findall(r'settings_write_(?:int|text)\(\s*"([a-z0-9_]+)"', text))
        names.update(re.findall(r'"/etc/flip/([a-z0-9_.]+)"', text))
        if source.name == "settings.c":
            names.update(re.findall(r'\brow\(c,[^;\n]*,\s*"([a-z0-9_]+)"\);', text))
    return names


class SettingsDeclared(unittest.TestCase):
    def test_every_settings_file_has_a_state_line(self):
        patterns, names = declared(), written()
        self.assertGreater(len(names), 15, "the scan found too few settings names: the sources changed shape")
        for expected in ("menu", "lock_notifications", "theme", "mobile_data", "shortcuts"):
            self.assertIn(expected, names)
        missing = sorted(name for name in names if not any(p.fullmatch("/etc/flip/" + name) for p in patterns))
        self.assertEqual(missing, [], "written by build/gui but not declared in tools/install/manifest.txt (state lines)")

    def test_the_scan_would_catch_an_undeclared_name(self):
        patterns = declared()
        self.assertFalse(any(p.fullmatch("/etc/flip/not_a_setting_anyone_declared") for p in patterns))


if __name__ == "__main__":
    unittest.main()
