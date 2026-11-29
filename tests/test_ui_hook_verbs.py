"""Every command the GUI writes literally for a tool it can only run through flip-hookd uses a verb the broker allows
(build/tools/flip-ui-hook.h). The GUI's host tests run it with a mocked job runner, so a verb missing from the table
passes every one of them and fails only on the phone: About phone's E-Label asked `flip-device-identity label`, the
broker refused it, and the page read "Unavailable". Commands built at run time (a verb chosen from a
variable) are not literals and are left to their own tests."""
import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "build/tools/flip-ui-hook.h"
GUI = ROOT / "build/gui"


def table():
    """{tool: allowed verbs} for the tools the broker runs by verb (UI_HOOK_VERBS)."""
    text = TABLE.read_text()
    lists = {name: re.findall(r'"([^"]*)"', body)
             for name, body in re.findall(r"UI_HOOK_LIST\((\w+),(.*?)\);", text)}
    tools = {}
    for name, rule, listed in re.findall(r'\.name = "([^"]+)",[^}]*?\.rule = (UI_HOOK_\w+)(?:,[^}]*?\.list = (\w+))?', text):
        if rule == "UI_HOOK_VERBS":
            tools[name] = set(lists[listed])
    return tools


def literal_commands(tools):
    """(file, tool, verb) for each literal argv in the GUI's sources: {"tool", "verb", ...} or {"tool", NULL}."""
    found = []
    for path in sorted(GUI.glob("*.c")):
        text = path.read_text(errors="replace")
        for tool in tools:
            # a NULL right after the tool is "no verb" only when it ends the array; {"tool", NULL, x, NULL} leaves the
            # verb's slot to be filled at run time
            for match in re.finditer(r'\{\s*"' + re.escape(tool) + r'"\s*,\s*("([^"]*)"|NULL\s*\})', text):
                found.append((path.name, tool, match.group(2) if match.group(2) is not None else ""))
    return found


class Verbs(unittest.TestCase):
    def test_every_literal_verb_is_allowed(self):
        tools = table()
        self.assertIn("flip-device-identity", tools)                  # the table was read
        found = literal_commands(tools)
        self.assertGreater(len(found), 10, "the scan found almost nothing: its patterns no longer match the sources")
        # as ui_hook_find routes them: flip-message goes to the broker only for its listed verbs (the others run as the
        # GUI's own user, on the person's own store); every other tool of the table always goes to the broker
        refused = [f"{name}: {tool} {verb!r}" for name, tool, verb in found
                   if verb not in tools[tool] and tool != "flip-message"]
        self.assertEqual(refused, [], "the broker refuses these GUI commands (build/tools/flip-ui-hook.h)")

    def test_the_e_label_verb_is_among_the_literals(self):
        self.assertIn(("settings.c", "flip-device-identity", "label"), literal_commands(table()))


if __name__ == "__main__":
    unittest.main()
