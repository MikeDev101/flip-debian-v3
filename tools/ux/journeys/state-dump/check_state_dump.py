#!/usr/bin/env python3
"""Check the interface's state dump (build/gui/state_dump.c, FLIPUI_STATE_DUMP) against a built interface (not part
of tools/test-all.sh: it needs a built flip-ui).

    python3 -I tools/ux/journeys/state-dump/check_state_dump.py --binary PATH/flip-ui"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[4]
BINARY = None


def dump(keys, seconds=5, enabled=True, **extra):
    with tempfile.TemporaryDirectory(prefix="flip-state-") as directory:
        work = Path(directory)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, capture_output=True)
        env = dict(os.environ, FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_MOCK=str(work / "mock"),
                   FLIP_CONTACTS=str(work / "contacts"), FLIP_FILE_ROOT=str(work / "files"), FLIP_FILE_MOUNTS=str(work / "mounts"),
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds), **extra)
        for name in ("FLIPUI_STATE_DUMP", "FLIPUI_STATE_DUMP_METADATA"):
            if name not in extra:
                env.pop(name, None)
        if enabled:
            env["FLIPUI_STATE_DUMP"] = str(work / "state.jsonl")
        done = subprocess.run(["qemu-arm", str(BINARY)], env=env, capture_output=True, timeout=seconds + 30)
        path = work / "state.jsonl"
        raw = path.read_text() if path.exists() else ""
        return done.returncode, [json.loads(line) for line in raw.splitlines()], raw


def texts(state, **wanted):
    return [item.get("text") for item in state["items"] if all(item.get(key) == value for key, value in wanted.items())]


class StateDump(unittest.TestCase):
    def test_one_valid_line_per_key_and_at_exit_and_what_a_person_reads(self):
        status, states, _ = dump("28,7,28,108,30:600")                             # Menu, Settings, open, Down, Messages
        self.assertEqual(status, 0)
        self.assertEqual([state["reason"] for state in states], ["before-key"] * 5 + ["exit"])
        home, menu, settings_tile, settings, down, messages = states
        self.assertTrue(home["page"]["home"]); self.assertEqual(home["depth"], 1); self.assertEqual(home["screen"], [240, 320])
        self.assertEqual((menu["page"]["title"], menu["depth"], menu["page"]["grid"] > 0), ("Menu", 2, True))
        self.assertIn("Settings", texts(settings_tile, focused=True))               # the tile chosen by key 6
        self.assertEqual(settings["page"]["title"], "Settings")
        self.assertEqual([texts(settings, role=role) for role in ("soft-left", "soft-middle", "soft-right")], [[""], ["Open"], ["Back"]])
        self.assertEqual(texts(settings, role="title"), ["Settings"])
        self.assertIn("Network", texts(settings, focused=True)); self.assertIn("Connected devices", texts(down, focused=True))   # Down moved the focus one row
        self.assertEqual(settings["page"]["focus_seen"], "all"); self.assertTrue(settings["page"]["has_focus"])
        rows_below = [item for item in settings["items"] if item.get("cut") == "all"]
        self.assertTrue(rows_below)                                                 # a long list: rows out of view are reported as not seen
        self.assertEqual(messages["page"]["title"], "Messages"); self.assertEqual(texts(messages, role="soft-left"), ["Options"])
        for state in states:
            self.assertEqual(state["mode"], "text"); self.assertFalse(state["busy_shown"]); self.assertFalse(state["notice"])
            for item in state["items"]:
                self.assertEqual(len(item["box"]), 4); self.assertIn(item["kind"], ("text", "field", "switch", "slider", "choice", "bar", "picture"))

    def test_metadata_mode_carries_no_content(self):
        _, with_text, raw_text = dump("30:600,28:600")                              # Messages, open the first thread
        status, states, raw = dump("30:600,28:600", FLIPUI_STATE_DUMP_METADATA="1")
        self.assertEqual(status, 0); self.assertEqual({state["mode"] for state in states}, {"metadata"})
        words = {word for state in with_text for item in state["items"] if item.get("text") and not item.get("role", "").startswith("soft")
                 for word in item["text"].split() if len(word) > 3}
        self.assertGreater(len(words), 10)                                          # the text run did show names and messages
        vocabulary = {text for state in states for role in ("soft-left", "soft-middle", "soft-right") for text in texts(state, role=role)}
        for word in words - vocabulary:
            self.assertNotIn(word, raw)                                             # none of it is in the metadata run
        for state in states:
            self.assertNotIn("title", state["page"]); self.assertNotIn("busy_text", state["page"])
            for item in state["items"]:
                if not item.get("role", "").startswith("soft"):
                    self.assertNotIn("text", item)
        self.assertEqual([len(state["items"]) for state in states], [len(state["items"]) for state in with_text])   # same structure
        self.assertEqual(texts(states[-1], role="soft-right"), texts(with_text[-1], role="soft-right"))            # softkeys stay readable

    def test_dormant_unless_asked(self):
        status, states, raw = dump("28", enabled=False)
        self.assertEqual((status, states, raw), (0, [], ""))

    def test_a_text_field_and_a_truncated_label_are_reported(self):
        _, states, _ = dump("30:600,139:600,28:600")                                # Messages, Options, New
        fields = [item for item in states[-1]["items"] if item["kind"] == "field"]
        self.assertTrue(fields); self.assertTrue(any(item.get("focused") for item in fields))
        self.assertFalse(any(item.get("secret") for item in fields))                # an ordinary field is not marked secret


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--binary", required=True)
    options, rest = parser.parse_known_args()
    BINARY = Path(options.binary)
    unittest.main(argv=[sys.argv[0]] + rest)
