"""Silent and Vibrate (stock ringer modes, docs/ui/sound-profile.md) on the real ARM interface: the modes below the
lowest volume level by the volume keys and on the Sound page, the stored numbers, and what follows a mode when a
message arrives (the tone only in Normal; the vibration by its switch in Normal, always in Vibrate, never in
Silent). The ring hook's half is tested with the hook."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
DOWN_KEY, UP_KEY = "114", "115"
SOUND = "28:900,7,28:900,108,108,108,28:900"                      # Menu, Settings, Sound & vibration
SOUND_PAGE = SOUND + ",28:900"                                    # its first row: Volume


def run(keys, settings=None, events=(), seconds=None, prepare=None, **extra):
    """PREPARE(work) adds to the fixtures; EXTRA are environment variables, "{work}" in them the fixtures' folder."""
    parts = [p for p in keys.split(",") if p]
    if seconds is None:
        seconds = str(3 + sum(int(p.split(":")[1]) if ":" in p else 200 for p in parts) // 1000 + (2 if events else 0))
    with tempfile.TemporaryDirectory(prefix="ringer-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        for name, value in dict({"volume": "7"}, **(settings or {})).items():       # 7 of 100: level 1 of 15
            (work / "settings" / name).write_text(value + "\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIPUI_EVENTS=str(work / "events"), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIPUI_DEVICE_LOG=str(work / "device"), FLIP_MESSAGE_TONES=str(work / "tones/notifications"))
        env.update({name: value.replace("{work}", tmp) for name, value in extra.items()})
        if prepare:
            prepare(work)
        def send():
            start = time.monotonic()
            for when, event in events:
                time.sleep(max(0, when - (time.monotonic() - start)))
                with (work / "events").open("a") as out:
                    out.write(f"{int(time.time())} {event}\n")
        feeder = threading.Thread(target=send); feeder.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        feeder.join()
        states = [json.loads(line) for line in (work / "dump").read_text().splitlines()]
        final = states[-1]
        read = lambda name: (work / "settings" / name).read_text().strip() if (work / "settings" / name).exists() else None
        return dict(title=final["page"]["title"], texts=[i["text"] for i in final["items"] if i.get("text")],
                    toasts=[i["text"] for s in states for i in s["items"] if i.get("role") == "toast"],
                    panels=[" ".join(i["text"] for i in s["items"] if i.get("role") == "volume" and i.get("text", "").isascii())
                            for s in states if s.get("volume")],
                    settings={p.name: p.read_text().strip() for p in (work / "settings").iterdir() if p.is_file()},
                    mode=read("ringer_mode"), volume=read("volume"),
                    jobs=(work / "jobs").read_text() if (work / "jobs").exists() else "",
                    device=(work / "device").read_text() if (work / "device").exists() else "")


def keys(*parts):
    return ",".join(parts)


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Steps(unittest.TestCase):
    def test_the_volume_keys_go_below_the_lowest_level_and_back(self):
        step = lambda key: key + ":500"
        s = run(keys(step(DOWN_KEY), "0:300"))
        self.assertEqual((s["panels"][-1], s["volume"], s["mode"]), ("Alert sounds 0", "0", None))
        s = run(keys(step(DOWN_KEY), step(DOWN_KEY), "0:300"))
        self.assertEqual((s["panels"][-1], s["mode"]), ("Vibrate", "1")); self.assertIn("vibrate 200", s["device"])   # felt
        s = run(keys(*[step(DOWN_KEY)] * 3, "0:300"))
        self.assertEqual((s["panels"][-1], s["mode"]), ("Silent", "0"))
        s = run(keys(*[step(DOWN_KEY)] * 5, "0:300"))                              # nothing below Silent
        self.assertEqual((s["panels"][-1], s["mode"], s["volume"]), ("Silent", "0", "0"))
        s = run(keys(step(UP_KEY), "0:300"), settings={"ringer_mode": "0", "volume": "0"})
        self.assertEqual((s["panels"][-1], s["mode"]), ("Vibrate", "1"))
        s = run(keys(step(UP_KEY), "0:300"), settings={"ringer_mode": "1", "volume": "0"})
        self.assertEqual((s["panels"][-1], s["mode"], s["volume"]), ("Alert sounds 1", "2", "7"))   # Normal at level 1, as stock

    def test_the_sound_page_shows_and_steps_the_modes(self):
        s = run(SOUND_PAGE, settings={"ringer_mode": "1", "volume": "0"})
        self.assertEqual(s["title"], "Volume"); self.assertIn("Vibrate", s["texts"]); self.assertNotIn("0 / 15", s["texts"])
        s = run(keys(SOUND_PAGE, "105:400"), settings={"ringer_mode": "1", "volume": "0"})          # Left
        self.assertIn("Silent", s["texts"]); self.assertEqual(s["mode"], "0")
        s = run(keys(SOUND_PAGE, "106:400", "106:400"), settings={"ringer_mode": "0", "volume": "0"})   # Right, Right
        self.assertIn("1 / 15", s["texts"]); self.assertEqual((s["mode"], s["volume"]), ("2", "7"))
        s = run(keys(SOUND_PAGE, "105:400", "105:400"))                                              # level 1: Left twice
        self.assertIn("Vibrate", s["texts"]); self.assertEqual((s["mode"], s["volume"]), ("1", "0"))
        s = run(keys(SOUND_PAGE, "106:400"))                                                       # Normal: the level
        self.assertIn("2 / 15", s["texts"]); self.assertEqual(s["mode"], None)

    def test_settings_sound_page_groups_everything_that_sounds_and_its_volume_row_follows(self):
        s = run(SOUND)
        self.assertEqual(s["title"], "Sound & vibration")
        rows = [t for t in s["texts"] if t in ("Volume", "Ringtone", "Message tone", "Call vibration", "Message vibration")]
        self.assertEqual(rows, ["Volume", "Ringtone", "Call vibration", "Message tone", "Message vibration"])
        self.assertIn("1 / 15", s["texts"])
        s = run(keys(SOUND, DOWN_KEY + ":500", DOWN_KEY + ":500", "0:300"))                          # the keys on this page
        self.assertIn("Vibrate", s["texts"]); self.assertEqual(s["mode"], "1")
        s = run(keys(SOUND, "28:900", "106:400", "106:400", "158:700", "0:300"))                    # the slider, then Back
        self.assertEqual(s["title"], "Sound & vibration"); self.assertIn("3 / 15", s["texts"])
        s = run("28:900,7,28:900,108,108,108,108,28:900")                                          # Notifications: notices only
        self.assertEqual(s["title"], "Notifications")
        for gone in ("Ringtone", "Message tone", "Call vibration", "Message vibration"):
            self.assertNotIn(gone, s["texts"])
        self.assertIn("Emergency alerts", s["texts"]); self.assertIn("Message previews", s["texts"])

    def test_a_damaged_mode_file_is_normal(self):
        for stored in ("9", "-1", "silent", ""):
            s = run(keys(DOWN_KEY + ":500", "0:300"), settings={"ringer_mode": stored})
            self.assertEqual(s["panels"][-1], "Alert sounds 0", stored)                # the level, not a mode


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class WhatFollows(unittest.TestCase):
    ARRIVES = ((1.6, "+FLIPSMS: received"),)

    def arrival(self, **settings):
        s = run("0:2500", settings=settings, events=self.ARRIVES)
        return "flip-audio-native notify" in s["jobs"], "vibrate 400" in s["device"]

    def test_a_message_in_each_mode(self):
        self.assertEqual(self.arrival(), (True, True))                                    # Normal: tone, vibration on
        self.assertEqual(self.arrival(message_vibration="0"), (True, False))              # Normal: the switch decides
        self.assertEqual(self.arrival(ringer_mode="1", message_vibration="0"), (False, True))   # Vibrate: always, no tone
        self.assertEqual(self.arrival(ringer_mode="0"), (False, False))                   # Silent: neither


if __name__ == "__main__":
    unittest.main()
