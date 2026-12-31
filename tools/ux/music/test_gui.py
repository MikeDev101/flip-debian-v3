#!/usr/bin/python3 -B
"""Music in the built interface (ARM, qemu-arm, fake framebuffers, mocked commands, synthetic fixtures): the user
journeys, the interruptions (incoming call, headset unplug), seeking, resume after a restart, empty and search states.
What each screen shows is read from the interface's own state dump (every visible text, with mocked commands only);
what playback was asked for is read from the job log (flip-music play --session TOKEN OFFSET PATH, and each
`flip-audio-control S:TOKEN stream-*` the platform sends).

    python3 -B tools/ux/music/test_gui.py [-v]       MUSIC_GUI_BINARY=<flip-ui> (default: built from this tree)"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import music_test_support as support
sys.path.insert(0, str(support.ROOT / "tools/ux/journeys"))
import harness

ACCENT = 0x88b4ff             # FLIP_ACCENT_HEX
BINARY = None                 # MUSIC_GUI_BINARY, else built from this tree's sources in setUpClass
# Music is the tenth tile of the Menu, under Camera (Clock took the ninth)
MENU = "28:600"; MUSIC = MENU + ",105:400,2,28:700"; SONGS = MUSIC + ",28:800"; NOW = SONGS + ",108,28:1200"
ALBUMS = MUSIC + ",108,108,28:800"; PLAYLISTS = MUSIC + ",108,108,108,28:800"; ROAD = PLAYLISTS + ",108,108,108,108,108,28:800"
ADD = SONGS + ",108,139:800,28:800"            # First Light's Options, Add to playlist
NOTE = ""                                   # LV_SYMBOL_AUDIO, the status-bar mark


class Run:
    def __init__(self, status, states, log, outer):
        self.status, self.states, self.log, self.outer = status, states, log, outer

    def texts(self, index=-1):
        return [item.get("text", "") for item in self.states[index].get("items", []) if item.get("text")]

    def toasts(self):
        return {item.get("text", "") for state in self.states for item in state.get("items", []) if item.get("role") == "toast"}

    def panels(self):
        """The volume keys' panel as read in each state: its texts in order (the symbol glyphs left out)."""
        return {" ".join(i.get("text", "") for i in state.get("items", []) if i.get("role") == "volume" and i.get("text", "").isascii())
                for state in self.states if state.get("volume")}

    def role(self, name, index=-1):
        for item in self.states[index].get("items", []):
            if item.get("role") == name:
                return item.get("text", "")
        return None

    def plays(self):
        return [(int(m.group(1)), m.group(2)) for m in (re.match(r"flip-music play --session [0-9a-f]{32} (\d+) (.*)$", l) for l in self.log) if m]

    def tokens(self):
        return [m.group(1) for m in (re.match(r"flip-music play --session ([0-9a-f]{32}) ", l) for l in self.log) if m]

    def controls(self):
        """(token, control) of every pause/resume/stop the interface sent (the platform logs them in previews)."""
        return [(m.group(1), m.group(2)) for m in (re.match(r"flip-audio-control S:([0-9a-f]{32}) (stream-\w+)$", l) for l in self.log) if m]


class Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global BINARY
        cls.store = support.temporary("music-gui-")
        if os.environ.get("MUSIC_GUI_BINARY"):
            BINARY = Path(os.environ["MUSIC_GUI_BINARY"])
        else:                         # never whatever build/gui/flip-ui is: it may be stale, or missing
            BINARY = harness.build_interface(Path(cls.store.name) / "tree")
        if not BINARY.is_file():      # a missing interface is a failure, never a silent skip (it hid 2026-11-18 runs)
            raise RuntimeError("no built interface at %s" % BINARY)
        cls.base = Path(cls.store.name) / "fixtures"
        subprocess.run([sys.executable, "-I", str(support.ROOT / "tools/ui-preview-fixtures.py"), str(cls.base)], check=True, capture_output=True)
        (cls.base / "mock/flip-message.notifications-ui").write_text("")        # nothing ahead of music on the outer display:
        (cls.base / "mock/flip-call-log.missed-newest").write_text("0\t\t0\t\n")  # no missed call either (in the fixtures since 9ffe360)
        cls.counter = 0
        cls.lock = threading.Lock()

    @classmethod
    def tearDownClass(cls):
        cls.store.cleanup()

    def fresh(self, *fixture_options):
        with self.lock:
            Gui.counter += 1; work = Path(self.store.name) / ("run%d" % Gui.counter)
        shutil.copytree(self.base, work, symlinks=True, copy_function=harness.share_or_copy)
        fixtures = os.environ.get("MUSIC_FIXTURES", str(support.HERE / "fixtures.py"))   # must-fail: the old fixtures
        subprocess.run([sys.executable, "-B", fixtures, str(work / "mock"), str(work / "files"), *fixture_options], check=True)
        return work

    def run_ui(self, work, keys, seconds=None, events=(), env=None, theme=None):
        seconds = seconds or int(1 + harness.duration_ms(keys) / 1000 + 3)
        for name in ("fb0", "fb1", "jobs.log", "state.jsonl", "events"):
            (work / name).unlink(missing_ok=True)
        (work / "events").write_text("")
        environment = dict(os.environ, FLIP_MEDIA_CACHE=str(work / "cache"), FLIPUI_GALLERY_TOKEN="9" * 32, FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_MOCK=str(work / "mock"),
                           FLIP_CONTACTS=str(work / "contacts"), FLIP_FILE_ROOT=str(work / "files"), FLIP_FILE_MOUNTS=str(work / "mounts"),
                           FLIPUI_EVENTS=str(work / "events"), FLIP_T9_DICT=str(support.ROOT / "build/rootfs-overlay/usr/share/flip/t9-en.tsv"),
                           FLIPUI_JOB_LOG=str(work / "jobs.log"), FLIPUI_STATE_DUMP=str(work / "state.jsonl"),
                           FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds), **(env or {}))
        if theme:
            environment["FLIPUI_THEME"] = theme
        writers = []
        def write_event(at, line):
            time.sleep(at)
            with open(work / "events", "a") as f:
                f.write("%d %s\n" % (time.time(), line))
        for at, line in events:
            target = (lambda at=at, line=line: (time.sleep(at), line())) if callable(line) else (lambda at=at, line=line: write_event(at, line))
            writers.append(threading.Thread(target=target)); writers[-1].start()
        with harness.host_slot():
            done = subprocess.run(["qemu-arm", str(BINARY)], env=environment, capture_output=True, timeout=seconds + 30)
        for writer in writers:
            writer.join()
        states = [json.loads(l) for l in (work / "state.jsonl").read_text().splitlines()] if (work / "state.jsonl").exists() else []
        log = (work / "jobs.log").read_text().splitlines() if (work / "jobs.log").exists() else []
        outer = (work / "fb1").read_bytes() if (work / "fb1").exists() else b""
        return Run(done.returncode, states, log, outer)

    def assertScreen(self, run, index, title, *texts):
        shown = run.texts(index)
        self.assertEqual(run.role("title", index), title, shown)
        for text in texts:
            self.assertIn(text, shown, (title, shown))

    # ---- the journey asked for: library -> play -> pause -> next -> back while playing -> lid closed card
    def test_journey_play_pause_next_back_lid(self):
        work = self.fresh()
        keys = SONGS + ",108,28:1200,28:200,28:700,106:1000,158:700,158:700,116=1:60,116=0:900,252=1:1500"
        run = self.run_ui(work, keys)
        self.assertEqual(run.status, 0)
        k = len(MUSIC.split(","))                  # dump index before key i is i; exit dump last
        self.assertScreen(run, k, "Music", "Songs", "Artists", "Albums", "Playlists", "Folders")
        self.assertScreen(run, k + 1, "Songs", "Copper Sky", "First Light", "Cedar Echo", "5:06")
        self.assertEqual(run.role("soft-middle", k + 1), "Play")
        self.assertEqual(run.role("soft-left", k + 2), "Options")             # focused song row: its Options
        self.assertScreen(run, k + 3, "Now playing", "First Light", "Cedar Echo")
        self.assertEqual(run.role("soft-middle", k + 3), "Pause")
        self.assertEqual(run.role("soft-middle", k + 4), "Play")              # paused
        self.assertEqual(run.role("soft-middle", k + 5), "Pause")             # resumed
        self.assertScreen(run, k + 6, "Now playing", "Glass Rain", "Aster Lane")   # next
        self.assertScreen(run, k + 7, "Songs", "Glass Rain")                  # Back: the list, music goes on
        self.assertScreen(run, k + 8, "Music", "Glass Rain", "Aster Lane", "Songs")   # the now-playing row
        self.assertIn(NOTE, " ".join(run.texts(k + 10)))                      # Home: the status-bar mark
        first, second = [p for _, p in run.plays()]
        a, b = run.tokens()
        self.assertTrue(first.endswith("03 First Light.mp3") and second.endswith("01 Glass Rain.mp3"), run.plays())
        self.assertNotEqual(a, b)                                             # one token per start, never reused
        # every control carries the token of the stream it is for; Back, Home and the lid stop nothing
        self.assertEqual(run.controls(), [(a, "stream-pause"), (a, "stream-resume"), (a, "stream-stop")])
        # the lid-closed card itself is proven by test_outer_card_follows_pause (same-minute comparisons)

    def test_volume_keys_stay_with_the_music_and_reach_the_ringer_modes_only_when_it_is_paused(self):
        """docs/ui/sound-profile.md: during playback Volume Down at the lowest level stays there (the keys are the
        music's); once paused, the same key goes below it to Vibrate."""
        work = self.fresh()
        settings = work / "settings"; settings.mkdir()
        (settings / "volume").write_text("7\n")                               # level 1 of 15
        mode = settings / "ringer_mode"
        playing = self.run_ui(work, NOW + ",114:600,114:600,114:600,0:300", env={"FLIP_SETTINGS_DIR": str(settings)})
        self.assertEqual(playing.role("soft-middle"), "Pause")                # still playing
        self.assertEqual(playing.panels(), {"Media 0"})   # the music's volume
        self.assertFalse(mode.exists()); self.assertEqual((settings / "volume").read_text().strip(), "0")
        paused = self.run_ui(work, NOW + ",28:700,114:600,0:300", env={"FLIP_SETTINGS_DIR": str(settings)})
        self.assertEqual(paused.role("soft-middle"), "Play")
        self.assertEqual(paused.panels(), {"Vibrate"}); self.assertEqual(mode.read_text().strip(), "1")

    def test_the_side_keys_of_a_closed_lid_are_the_music_s(self):
        """docs/ui/outer-display.md: held, the volume keys are next and previous; the ringer key pauses and plays; the
        ringer mode stays. After a pause of theirs it can go on; one made before the lid closed stays."""
        work = self.fresh()
        settings = work / "settings"; settings.mkdir(); (settings / "volume").write_text("60\n"); (settings / "ringer_mode").write_text("2\n")
        env = {"FLIP_SETTINGS_DIR": str(settings)}
        hold = lambda key: ",%s=1:700,%s=0:900" % (key, key)
        run = self.run_ui(work, NOW + ",252=1:800,183:300,183:700" + hold(114) + hold(115) + ",0:300", env=env)
        a, b, c = run.tokens()
        self.assertEqual([p.split("/")[-1] for _, p in run.plays()], ["03 First Light.mp3", "01 Glass Rain.mp3", "03 First Light.mp3"])
        self.assertEqual(run.controls(), [(a, "stream-pause"), (a, "stream-resume"), (a, "stream-stop"), (b, "stream-stop")])
        self.assertEqual(((settings / "volume").read_text(), (settings / "ringer_mode").read_text()), ("60\n", "2\n"))
        run = self.run_ui(self.fresh(), NOW + ",252=1:800,115:600,0:300", env=env)           # a short press: the volume
        self.assertLess(int((settings / "volume").read_text()), 60); self.assertEqual(len(run.plays()), 1)
        (settings / "volume").write_text("60\n")
        run = self.run_ui(self.fresh(), NOW + ",252=1:800,114:600,0:300", env=env)           # the keys change places with the lid
        self.assertGreater(int((settings / "volume").read_text()), 60)
        (settings / "volume").write_text("60\n")
        run = self.run_ui(self.fresh(), NOW + ",28:600,252=1:800,183:600,115:600" + hold(115) + ",0:300", env=env)   # paused before
        self.assertNotIn("stream-resume", [c for _, c in run.controls()]); self.assertEqual(len(run.plays()), 1)
        run = self.run_ui(self.fresh(), NOW + ",252=1:800,183:600,252=0:1500,252=1:600,183:600,0:300", env=env)      # opened in between
        self.assertEqual(run.controls()[0][1], "stream-pause"); self.assertNotIn("stream-resume", [c for _, c in run.controls()]); self.assertEqual(len(run.plays()), 1)
        self.assertEqual(((settings / "volume").read_text(), (settings / "ringer_mode").read_text()), ("60\n", "2\n"))

    def test_the_volume_is_shown_on_the_outer_display(self):
        """For 3 s after a volume key while something plays: 15 segments along the foot, over the title and artist."""
        settings = self.fresh() / "settings"; settings.mkdir()
        def segments(stored, keys, after=1):           # how many are lit, or None: no bar. AFTER: seconds from the last key to the look
            (settings / "volume").write_text(stored)
            keys = NOW + ",252=1:800," + keys
            outer = self.run_ui(self.fresh(), keys, seconds=int(harness.duration_ms(keys) / 1000 + 1 + after), env={"FLIP_SETTINGS_DIR": str(settings)}).outer
            middles = [outer[(116 * 128 + 4 + 8 * i + 3) * 2:][:2] for i in range(15)]
            accent = (ACCENT >> 19 << 11 | (ACCENT >> 10 & 63) << 5 | (ACCENT >> 3 & 31)).to_bytes(2, "little")
            return None if b"\0\0" in middles else middles.count(accent)
        self.assertEqual(segments("60\n", "114:300"), 10)
        self.assertEqual(segments("60\n", "115:300"), 8)
        self.assertEqual(segments("7\n", "115:300"), 0)
        self.assertEqual(segments("100\n", "114:300"), 15)
        self.assertIsNone(segments("60\n", "114:300", after=6))
        self.assertIsNone(segments("60\n", "183:600,114:300"))            # paused: the keys change nothing and show nothing

    def test_the_press_that_lights_a_dark_outer_display_does_only_that(self):
        work = self.fresh(); settings = work / "settings"; settings.mkdir(); (settings / "volume").write_text("60\n")
        for wake in ("183:700", "114=1:700,114=0:700", "212:700"):
            run = self.run_ui(self.fresh(), NOW + ",252=1:11500," + wake + ",0:300", env={"FLIP_SETTINGS_DIR": str(settings)})
            self.assertEqual(len(run.plays()), 1); self.assertNotIn("stream-pause", [c for _, c in run.controls()])
            self.assertEqual((settings / "volume").read_text(), "60\n")
        run = self.run_ui(self.fresh(), NOW + ",252=1:11500,183:700,183:700,0:300", env={"FLIP_SETTINGS_DIR": str(settings)})
        self.assertEqual(run.controls()[0][1], "stream-pause")

    def test_outer_card_follows_pause(self):
        """Three runs in one clock minute (else again): the outer display shows the time, so only runs of the same
        minute compare. Playing: the music card, not the clock. Paused: the clock, exactly as with nothing played."""
        for attempt in range(6):
            minute = time.strftime("%H:%M")
            playing = self.run_ui(self.fresh(), NOW + ",252=1:1500")
            paused = self.run_ui(self.fresh(), NOW + ",28:600,252=1:1500")
            idle = self.run_ui(self.fresh(), "252=1:1500")
            if time.strftime("%H:%M") == minute:
                break
        else:
            self.skipTest("the clock minute changed during every attempt")
        self.assertNotEqual(playing.outer, idle.outer)
        self.assertEqual(paused.outer, idle.outer)

    def test_what_plays_goes_before_a_missed_call_already_told(self):
        for keys in (NOW + ",252=1:1500", NOW + ",252=1:800,183:300,183:800"):
            missed, playing = self.fresh(), self.fresh()
            for work in (missed, playing): (work / "mock/flip-call-log.missed-newest").write_text("1\t+15550100177\t1797944400\t\n")
            told = self.run_ui(missed, "252=1:1500"); played = self.run_ui(playing, keys)
            cover = lambda outer: outer[(30 * 128 + 36) * 2:][:2] != b"\0\0"      # the picture's corner, where a card has nothing
            self.assertTrue(cover(played.outer)); self.assertFalse(cover(told.outer))

    # ---- interruptions
    def test_incoming_call_pauses_and_the_end_resumes_where_it_was(self):
        work = self.fresh()
        keys = NOW + ",0:9000"
        ring = '+FLIPCALL: 4,1,1,"+15550100100"'
        run = self.run_ui(work, keys, events=[(7.0, ring), (9.5, "+FLIPCALL: idle")], seconds=14)
        plays = run.plays()
        self.assertEqual(len(plays), 2, run.log)
        self.assertEqual(plays[0][0], 0)
        self.assertEqual(plays[1][1], plays[0][1])                            # the same song
        self.assertTrue(1000 <= plays[1][0] <= 5000, plays)                    # where it was when the call came
        self.assertEqual(run.controls(), [(run.tokens()[0], "stream-stop")])     # the first stream's own stop

    def test_a_call_after_a_pause_does_not_start_music(self):
        work = self.fresh()
        run = self.run_ui(work, NOW + ",28:600,0:7000", events=[(7.0, '+FLIPCALL: 4,1,1,"+15550100100"'), (8.5, "+FLIPCALL: idle")], seconds=13)
        self.assertEqual(len(run.plays()), 1, run.log)

    def test_headset_unplug_pauses_and_plugging_back_does_not_resume(self):
        work = self.fresh()
        # Plugged while playing, then unplugged: the interface acts on a change of the jack (it reads the jack's
        # state at start), so the fixture plugs the headphones in before taking them out.
        run = self.run_ui(work, NOW + ",4098=1:800,4098=0:800,4098=1:800")
        n = len(NOW.split(","))
        # Dump i is taken just before scripted entry i: n is before the plug, n + 1 after it, n + 2 after the unplug.
        self.assertEqual(run.role("soft-middle", n), "Pause")                  # playing
        self.assertEqual(run.role("soft-middle", n + 1), "Pause")              # plugged in: still playing
        self.assertEqual(run.role("soft-middle", n + 2), "Play")               # unplugged: paused
        self.assertEqual(run.role("soft-middle", -1), "Play")
        self.assertEqual([c for _, c in run.controls()], ["stream-pause", "stream-stop"])
        self.assertEqual(len(run.plays()), 1)

    # ---- keys of Now playing (stock MediaPlaybackActivity)
    def test_hold_right_seeks_and_release_plays_from_there(self):
        run = self.run_ui(self.fresh(), NOW + ",106=1:2600,106=0:800")
        plays = run.plays()
        self.assertEqual(len(plays), 2, run.log)
        self.assertEqual(plays[0][1], plays[1][1])
        self.assertTrue(15000 <= plays[1][0] <= 35000, plays)                  # 10x real time for the first 5 s
        self.assertNotIn("Glass Rain", " ".join(run.texts(-1)))              # still the same song

    def test_left_restarts_after_5_s_else_previous(self):
        run = self.run_ui(self.fresh(), NOW + ",0:6000,105:800,105:900")
        plays = run.plays()
        self.assertEqual([offset for offset, _ in plays], [0, 0, 0], run.log)
        self.assertEqual(plays[1][1], plays[0][1])                            # restart the song
        self.assertTrue(plays[2][1].endswith("Copper Sky.mp3"), plays)        # then the one before

    def test_a_pause_lets_the_sound_output_go(self):
        """The owner, on the phone: while a song was paused, key sounds stayed silent (and message tones, up to a minute)."""
        run = self.run_ui(self.fresh(), NOW + ",0:1500,28:900,28:900")
        self.assertEqual([c for _, c in run.controls()], ["stream-pause", "stream-stop"])
        plays = run.plays()
        self.assertEqual((len(plays), plays[0][1]), (2, plays[1][1]))
        self.assertGreater(plays[1][0], 1000)                                  # from its place

    def test_stop(self):
        work = self.fresh()
        run = self.run_ui(work, NOW + ",139:800,28:900")
        self.assertEqual([c for _, c in run.controls()], ["stream-stop"])
        self.assertScreen(run, -1, "Songs")                                    # Now playing closed
        self.assertNotIn("First Light", self.run_ui(work, MUSIC).texts(-1))    # nor after a restart

    def test_end_stops_what_is_paused_and_only_that(self):
        end = ",116=1:200,116=0:700,"
        run = self.run_ui(self.fresh(), NOW + ",28:900" + end + MUSIC)
        self.assertNotIn("First Light", run.texts(-1))
        work = self.fresh()
        run = self.run_ui(work, NOW + end + MUSIC)                             # playing: it goes on
        self.assertIn("First Light", run.texts(-1))
        self.assertEqual(run.controls(), [])
        run = self.run_ui(work, end[1:] + MUSIC)                               # put back at the start: its place stays
        self.assertIn("First Light", run.texts(-1))

    def test_play_mode_shuffle_is_kept(self):
        work = self.fresh()
        run = self.run_ui(work, NOW + ",139:800,108,28:800,103,103,28:900,139:800,108,28:800")
        self.assertScreen(run, -1, "Play mode", "Shuffle", "Repeat one song", "Repeat all songs")
        shown = [i for i in run.states[-1]["items"] if i.get("text") == "Shuffle"]
        self.assertTrue(shown and shown[0].get("focused"), run.states[-1])   # the mode in force is the one focused

    # ---- states
    def test_empty_library(self):
        run = self.run_ui(self.fresh("--empty"), SONGS + ",28:600")
        self.assertScreen(run, -1, "Songs", "No songs")
        self.assertEqual(run.role("soft-middle", -1), "")
        self.assertEqual(run.plays(), [])

    def test_search_and_no_matches(self):
        run = self.run_ui(self.fresh(), SONGS + ",5,6:900,10,10,10,10:900")
        n = len(SONGS.split(","))
        shown = run.texts(n + 2)
        self.assertIn("Glass Rain", shown); self.assertNotIn("Copper Sky", shown)
        self.assertIn("No matches", run.texts(-1))
        self.assertEqual(run.role("soft-middle", -1), "")

    def test_long_list_pages(self):
        run = self.run_ui(self.fresh("--rows", "60"), SONGS + ",108=1:6000,108=0:500,28:900")
        self.assertIn("Previous", run.texts(-1))
        self.assertIn("Tone 038", " ".join(run.texts(-1)))

    def test_unavailable_and_loading(self):
        run = self.run_ui(self.fresh("--empty-no-index"), SONGS)
        self.assertIn("Music unavailable", run.texts(-1))
        run = self.run_ui(self.fresh("--empty-no-index"), SONGS, env={"FLIPUI_MOCK_DELAY_MS": "5000"})
        self.assertIn("Loading", run.texts(-1))

    # ---- Options: Details and Delete through the shared components
    def test_details_show_tags_and_file(self):
        run = self.run_ui(self.fresh(), NOW + ",139:800,108,108,108,108,28:800")   # Stop, Play mode, Add to playlist, Share, Details
        self.assertScreen(run, -1, "Details", "Title", "First Light", "Artist", "Cedar Echo", "Album", "Field Notes", "Length", "5:06",
                          "Name", "03 First Light.mp3")

    def test_delete_the_playing_song_moves_on(self):
        work = self.fresh()
        target = next((work / "files/Music").rglob("03 First Light.mp3"))
        run = self.run_ui(work, NOW + ",139:800,108,108,108,108,108,28:800,139:1200")
        self.assertFalse(target.exists())
        plays = run.plays()
        self.assertEqual(len(plays), 2, run.log)
        self.assertTrue(plays[1][1].endswith("Glass Rain.mp3"))
        self.assertGreaterEqual(run.log.count("flip-music-index update"), 1)

    # ---- Found on the phone: deleting the current song while paused left Now playing, the daemon's
    # paused stream and the helper on the deleted file. Its stream ends at once; the queue goes on in the same state.
    DELETE = ",139:800,108,108,108,108,108,28:800,139:1200"     # Now playing: Options, the sixth entry, confirm

    def test_delete_the_paused_current_song_releases_it_and_stays_paused(self):
        work = self.fresh()
        target = next((work / "files/Music").rglob("03 First Light.mp3"))
        run = self.run_ui(work, NOW + ",28:700" + self.DELETE + ",0:800")
        self.assertFalse(target.exists())
        token = run.tokens()[0]
        self.assertIn((token, "stream-stop"), run.controls())                # the paused stream is released now
        self.assertEqual(len(run.plays()), 1, run.log)                         # paused stays paused: nothing started
        self.assertScreen(run, -1, "Now playing", "Glass Rain", "Aster Lane")  # the next song, at its start
        self.assertEqual(run.role("soft-middle", -1), "Play")
        self.assertTrue(any(t.startswith("0:00 / ") for t in run.texts(-1)), run.texts(-1))

    def test_delete_the_playing_current_song_stops_it_and_plays_the_next(self):
        work = self.fresh()
        run = self.run_ui(work, NOW + self.DELETE + ",0:800")
        a, b = run.tokens()
        self.assertIn((a, "stream-stop"), run.controls())
        self.assertTrue(run.plays()[1][1].endswith("01 Glass Rain.mp3"), run.plays())
        self.assertEqual(run.role("soft-middle", -1), "Pause")

    def test_delete_the_last_song_closes_now_playing_and_the_music_row(self):
        work = self.fresh()
        untagged = MUSIC + ",108,108,108,108,28:800,108,108,108,108,28:800,28:1200"   # Folders, Untagged, its one song
        run = self.run_ui(work, untagged + self.DELETE + ",0:800,158:800,158:800")
        self.assertFalse((work / "files/Music/Untagged/voice memo 2.wav").exists())
        self.assertIn((run.tokens()[0], "stream-stop"), run.controls())
        titles = [run.role("title", i) for i in range(len(run.states))]
        self.assertEqual(titles[-1], "Music")
        self.assertNotIn("Now playing", titles[-3:])                           # it closed by itself
        self.assertNotIn("voice memo 2", run.texts(-1))                        # no now-playing row
        self.assertNotIn(NOTE, " ".join(run.texts(-1)))                        # no status-bar mark

    def test_a_current_song_that_vanishes_is_released(self):
        work = self.fresh()
        target = next((work / "files/Music").rglob("03 First Light.mp3"))
        def vanish():
            target.unlink()
            library = work / "mock/music-library.tsv"
            library.write_text("".join(l for l in library.read_text().splitlines(True) if "First Light" not in l))
            update = work / "mock/flip-music-index.update"
            update.write_text(update.read_text().replace("\t0\t0\t0\n", "\t1\t1\t0\n"))
        n = len(NOW.split(","))
        run = self.run_ui(work, NOW + ",28:700,0:7000", events=[(1.0 + harness.duration_ms(NOW + ",28:700") / 1000 + 1.0, vanish)])
        self.assertIn((run.tokens()[0], "stream-stop"), run.controls())
        self.assertEqual(len(run.plays()), 1)
        self.assertScreen(run, -1, "Now playing", "Glass Rain")
        self.assertEqual(run.role("soft-middle", -1), "Play")


    # ---- album pictures, album artist, playlists, plays, alarms (2026-11-18)
    @staticmethod
    def pixel(work, x, y):
        data = (work / "fb0").read_bytes(); at = (y * 256 + x) * 4
        return tuple(data[at:at + 3])

    def assertColour(self, got, want, what=""):
        self.assertTrue(all(abs(a - b) <= 12 for a, b in zip(got, want)), (what, got, want))

    def thumbnail_requests(self, run):
        return [l for l in run.log if l.startswith("flip-media thumbnails --side ")]

    FIELD, MORNING, TILE = (0x2f, 0x6f, 0x5e), (0x24, 0x47, 0x6b), (0xcf, 0xd6, 0xe0)

    def test_albums_show_their_pictures_and_the_designed_fallback(self):
        work = self.fresh()
        run = self.run_ui(work, ALBUMS + ",0:1500")
        self.assertColour(self.pixel(work, 14, 53), self.FIELD, "Field Notes: the picture inside its songs")
        self.assertColour(self.pixel(work, 14, 109), self.TILE, "Low Tide: none, the note on its tile")
        self.assertColour(self.pixel(work, 14, 165), self.MORNING, "Morning Static: its folder's picture file")
        asked = " ".join(self.thumbnail_requests(run))
        self.assertIn("--side 40 ", asked)
        self.assertIn("Field Notes/01 Long Weekend.mp3", asked); self.assertIn("Morning Static/cover.jpg", asked)
        self.assertNotIn("Low Tide", asked)                                   # nothing asked for an album without one

    def test_pictures_of_albums_below_the_first_screen_come_when_scrolled_to(self):
        work = self.fresh("--many-albums")
        run = self.run_ui(work, ALBUMS + "," + ",".join(["108:250"] * 12) + ",0:1500")
        self.assertIn("Shelf 7", run.texts(-1))
        focused = [i for i, t in enumerate(run.texts(-1)) if t == "Shelf 7"]
        asked = " ".join(self.thumbnail_requests(run))
        self.assertIn("Shelf 7/01 Track.mp3", asked)                          # asked for once it was on screen
        self.assertGreaterEqual(len(self.thumbnail_requests(run)), 2)         # in more than the first batch

    def test_a_picture_that_cannot_be_made_keeps_the_note(self):
        work = self.fresh("--no-pictures")
        self.run_ui(work, ALBUMS + ",0:1500")
        self.assertColour(self.pixel(work, 14, 53), self.TILE)

    def test_album_artist_keeps_an_album_whole(self):
        work = self.fresh()
        run = self.run_ui(work, ALBUMS + ",108,108,108,28:900,0:300,158:600,158:600,103,28:900")
        n = len(ALBUMS.split(","))
        albums = run.texts(n)
        self.assertEqual(albums.count("Paper Lanterns"), 1, albums)           # Night Choir's track stays in it
        self.assertScreen(run, n + 4, "Paper Lanterns", "Glass Rain", "Northbound", "Night Choir", "Quiet Engines")
        self.assertScreen(run, -1, "Artists", "Night Choir", "Aster Lane")

    def test_now_playing_shows_the_songs_picture_else_the_note(self):
        work = self.fresh()
        self.run_ui(work, NOW + ",0:1200")
        self.assertColour(self.pixel(work, 62, 56), self.FIELD, "First Light")
        work = self.fresh()
        self.run_ui(work, SONGS + ",108,108,108,28:1200,0:1200")              # Harbor Lights, Low Tide: none
        self.assertColour(self.pixel(work, 62, 56), self.TILE, "Harbor Lights")

    def test_playlists_lists_made_lists_then_files(self):
        run = self.run_ui(self.fresh(), PLAYLISTS + ",0:300,108:300")
        n = len(PLAYLISTS.split(","))
        self.assertEqual([t for t in run.texts(n) if t in ("Shuffle all", "Recently added", "Most played", "Recently played", "Evening", "Road trip")],
                         ["Shuffle all", "Recently added", "Most played", "Recently played", "Evening", "Road trip"])
        self.assertEqual((run.role("soft-left", n), run.role("soft-middle", n)), ("Options", "Play"))   # Shuffle all plays
        self.assertEqual(run.role("soft-middle", -1), "Open")

    def test_a_playlist_plays_in_its_own_order(self):
        work = self.fresh()
        run = self.run_ui(work, ROAD + ",28:1000,106:1000,106:1000")
        n = len(ROAD.split(","))
        self.assertScreen(run, n, "Road trip", "First Light", "Glass Rain", "Small Hours")
        self.assertEqual([Path(p).name for _, p in run.plays()], ["03 First Light.mp3", "01 Glass Rain.mp3", "02 Small Hours.mp3"])

    def test_add_to_playlist_appends_one_line_and_keeps_the_rest(self):
        work = self.fresh()
        road = work / "files/Music/Road trip.m3u"; before = road.read_text()
        run = self.run_ui(work, ADD + ",108,108,28:900,0:300")
        self.assertEqual(road.read_text(), before + "Cedar Echo/Field Notes/03 First Light.mp3\n")
        self.assertIn("Added to Road trip", run.toasts())
        self.assertEqual(run.role("title", -1), "Songs")
        self.assertScreen(run, len(ADD.split(",")), "Add to playlist", "New playlist", "Evening", "Road trip")

    def test_add_to_a_new_playlist(self):
        work = self.fresh()
        run = self.run_ui(work, ADD + ",28:800,28:900,0:300,0:2600")
        created = work / "files/Music/New playlist 1.m3u"
        self.assertEqual(created.read_text(), "#EXTM3U\nCedar Echo/Field Notes/03 First Light.mp3\n")
        self.assertIn("Added to New playlist 1", run.toasts())
        self.assertEqual(run.role("title", -1), "Songs")
        self.assertGreaterEqual(run.log.count("flip-music-index update"), 2)   # the index lists it next

    def test_a_new_playlist_never_replaces_a_file(self):
        work = self.fresh()
        taken = work / "files/Music/New playlist 1.m3u"; taken.write_text("#EXTM3U\nkept\n")   # not indexed yet
        run = self.run_ui(work, PLAYLISTS + ",139:800,108,28:800,28:900,0:300")
        self.assertIn("Name already used", run.toasts())
        self.assertEqual(run.role("title", -1), "New playlist")
        self.assertEqual(taken.read_text(), "#EXTM3U\nkept\n")

    def test_remove_from_playlist(self):
        work = self.fresh()
        road = work / "files/Music/Road trip.m3u"
        run = self.run_ui(work, ROAD + ",108,139:800,108,108,28:900,0:300")
        self.assertEqual(road.read_text(), "#EXTM3U\nLost/gone.mp3\nCedar Echo/Field Notes/03 First Light.mp3\nBlue Harbor/Low Tide/02 Small Hours.mp3\n")
        self.assertIn("Removed", run.toasts())
        self.assertNotIn("Glass Rain", run.texts(-1)); self.assertIn("Small Hours", run.texts(-1))
        self.assertTrue((work / "files/Music/Aster Lane/Paper Lanterns/01 Glass Rain.mp3").exists())   # the song stays

    def test_rename_a_playlist(self):
        work = self.fresh()
        before = (work / "files/Music/Road trip.m3u").read_text()
        run = self.run_ui(work, PLAYLISTS + ",108,108,108,108,108,139:800,108,108,28:800,48:200,48:200,48:200,48:200,48:200,28:900")
        self.assertFalse((work / "files/Music/Road trip.m3u").exists())
        self.assertEqual((work / "files/Music/Road.m3u").read_text(), before)
        self.assertScreen(run, -1, "Playlists", "Road")
        self.assertNotIn("Road trip", run.texts(-1))

    def test_delete_a_playlist_asks_first(self):
        work = self.fresh()
        run = self.run_ui(work, PLAYLISTS + ",108,108,108,108,108,139:800,108,108,108,28:800,139:900")
        self.assertIn("Delete playlist?", [run.role("title", i) for i in range(len(run.states))])
        self.assertFalse((work / "files/Music/Road trip.m3u").exists())
        self.assertNotIn("Road trip", run.texts(-1))
        self.assertTrue((work / "files/Music/Cedar Echo/Field Notes/03 First Light.mp3").exists())

    def test_a_playlist_that_cannot_be_read(self):
        run = self.run_ui(self.fresh("--lost-playlist"), PLAYLISTS + ",108,108,108,108,28:800")
        self.assertScreen(run, -1, "Evening", "Playlist unavailable")

    def test_a_failed_write_changes_nothing_and_says_so(self):
        work = self.fresh()
        road = work / "files/Music/Road trip.m3u"; before = road.read_text()
        run = self.run_ui(work, ADD + ",108,108,28:900,0:300", env={"FLIPUI_WRITE_FAIL": "1"})
        self.assertEqual(road.read_text(), before)
        self.assertIn("Could not save", run.toasts()); self.assertNotIn("Added to Road trip", run.toasts())
        self.assertEqual(run.role("title", -1), "Add to playlist")

    def test_most_played_and_recently_added(self):
        run = self.run_ui(self.fresh(), PLAYLISTS + ",108,108,28:900,158:600,103,28:900")
        n = len(PLAYLISTS.split(",")) + 3
        most = [t for t in run.texts(n) if t in ("First Light", "Copper Sky", "Night Bus")]
        self.assertEqual(most, ["First Light", "Copper Sky", "Night Bus"])
        self.assertScreen(run, -1, "Recently added", "Copper Sky", "First Light", "Harbor Lights", "Kite Season", "Long Weekend", "Small Hours")
        self.assertNotIn("Glass Rain", run.texts(-1))                          # added 30 days ago

    def test_plays_are_counted_and_kept(self):
        work = self.fresh()
        self.run_ui(work, NOW + ",0:6500")
        plays = (work / "mock/music-plays").read_text()
        self.assertRegex(plays, r"(?m)^7\t\d+\tphone\t\S.*/03 First Light\.mp3$")   # 6 before, one more

    def test_shuffle_all_plays_everything_shuffled(self):
        work = self.fresh()
        run = self.run_ui(work, PLAYLISTS + ",28:1200")
        self.assertEqual(len(run.plays()), 1)
        self.assertEqual(run.role("title", -1), "Now playing")
        self.assertTrue((work / "mock/music-state").read_text().startswith("3\t2\t0\t"))   # Shuffle, the whole library

    def test_album_options_play_and_add_to_playlist(self):
        work = self.fresh()
        run = self.run_ui(work, ALBUMS + ",139:800,28:1200")
        self.assertTrue(run.plays()[0][1].endswith("Field Notes/01 Long Weekend.mp3"), run.plays())
        work = self.fresh(); road = work / "files/Music/Road trip.m3u"; before = road.read_text()
        run = self.run_ui(work, ALBUMS + ",139:800,108,28:800,108,108,28:900")
        self.assertEqual(road.read_text(), before + "".join("Cedar Echo/Field Notes/%s.mp3\n" % t for t in ("01 Long Weekend", "02 Copper Sky", "03 First Light")))

    def test_a_playlist_queue_is_restored_after_a_restart(self):
        work = self.fresh()
        self.run_ui(work, ROAD + ",28:1000,0:1500,28:700")                    # play from Road trip, pause
        state = (work / "mock/music-state").read_text()
        self.assertTrue(state.startswith("3\t0\t4\t%s\t" % (work / "files/Music/Road trip.m3u")), state)
        second = self.run_ui(work, MUSIC + ",28:800,28:900,106:1000")         # the row, Play, Next
        self.assertEqual([Path(p).name for _, p in second.plays()], ["03 First Light.mp3", "01 Glass Rain.mp3"])   # its order

    def test_an_alarm_pauses_music_and_it_resumes_after(self):
        """Stock DeskClock takes AUDIOFOCUS_GAIN_TRANSIENT (AsyncRingtonePlayer .line 372) and MediaPlaybackService
        resumes on AUDIOFOCUS_GAIN (MediaPlaybackService$1 .line 273-281): music goes on when the alarm is stopped."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        work = self.fresh()
        settings = work / "settings"
        subprocess.run([sys.executable, "-I", str(support.ROOT / "tools/ux/clock-alarm/clock_fixture.py"), str(settings), "2026-11-18 06:20"],
                       env=dict(os.environ, TZ="America/New_York"), check=True, capture_output=True)
        zone = work / "zone"; zone.mkdir(); shutil.copy("/usr/share/zoneinfo/America/New_York", zone / "localtime")
        (work / "mock/flip-audio-native.alarm").write_text("#hang\n")         # the alarm sounds until it is stopped
        start = int(datetime(2026, 11, 18, 6, 29, 50, tzinfo=ZoneInfo("America/New_York")).timestamp())
        run = self.run_ui(work, NOW + ",0:9000,139:2500", env={"FLIP_SETTINGS_DIR": str(settings), "FLIPUI_TIMEZONE_DIR": str(zone),
                                                               "FLIPUI_ALARM_CLOCK": "0:%d" % start})
        plays = run.plays(); tokens = run.tokens()
        self.assertEqual(len(plays), 2, run.log)
        self.assertIn((tokens[0], "stream-stop"), run.controls())             # the alarm took the speaker
        self.assertEqual(plays[1][1], plays[0][1])                            # the same song, where it was
        self.assertGreaterEqual(plays[1][0], 3000)
        alarm = [i for i, l in enumerate(run.log) if l.startswith("flip-audio-native alarm")]
        resumed = [i for i, l in enumerate(run.log) if l.startswith("flip-music play") and tokens[1] in l]
        self.assertTrue(alarm and resumed and alarm[0] < resumed[0], run.log)
        self.assertEqual(run.role("soft-middle", -1), "Pause")

    def test_resume_where_stopped_after_a_restart(self):
        work = self.fresh()
        first = self.run_ui(work, NOW + ",0:3000,28:700")                    # play about 3 s, pause
        state = (work / "mock/music-state").read_text()
        self.assertRegex(state, r"^3\t0\t0\t\t\S.*First Light\.mp3\t\d+\tphone\t\d+\t\d+\t\d+\n$")
        saved = int(state.split("\t")[5])
        self.assertTrue(2000 <= saved <= 5000, saved)
        second = self.run_ui(work, MUSIC + ",28:800,28:900")                  # a new interface: Music, the row, OK
        n = len(MUSIC.split(","))
        self.assertScreen(second, n, "Music", "First Light", "Songs")
        self.assertEqual(second.role("soft-middle", n + 1), "Play")
        self.assertEqual(second.plays(), [(saved, first.plays()[0][1])])

    def test_dark_theme_renders_every_music_screen(self):
        run = self.run_ui(self.fresh(), NOW + ",139:800,158:600,158:600,158:600", theme="dark")
        self.assertEqual(run.status, 0)
        titles = [run.role("title", i) for i in range(len(run.states))]
        for title in ("Music", "Songs", "Now playing", "Options"):              # every music screen was on show
            self.assertIn(title, titles)
        for state in run.states:
            for item in state.get("items", []):
                if item.get("kind") == "text" and item.get("text") and state is not run.states[0]:
                    self.assertFalse(item.get("truncated") and item.get("role") in ("soft-left", "soft-middle", "soft-right", "title"), item)

    # ---- the library keeps up without polling; actions act on the file that was shown
    def updates(self, run):
        return run.log.count("flip-music-index update")

    def test_new_watches_are_followed_by_one_more_update_then_none(self):
        run = self.run_ui(self.fresh(), SONGS + ",0:5000")
        self.assertEqual(self.updates(run), 2, run.log)        # a run that added watches is checked once more

    def test_a_song_created_after_the_first_update_is_seen(self):
        work = self.fresh()
        folder = work / "files/Music/Blue Harbor/Low Tide"
        created = lambda: (folder / "04 New Arrival.mp3").write_bytes(b"new")
        run = self.run_ui(work, SONGS + ",0:9000", events=[(6.0, created)])
        self.assertEqual(self.updates(run), 3, run.log)

    def test_hidden_files_are_not_news_but_nomedia_is(self):
        work = self.fresh("--quiet-folder")
        hidden = lambda: (work / "files/Music/.partial-download").write_bytes(b"x")
        run = self.run_ui(work, SONGS + ",0:8000", events=[(6.0, hidden)])
        self.assertEqual(self.updates(run), 2, run.log)
        work = self.fresh("--quiet-folder")
        unhide = lambda: (work / "files/Music/Quiet/.nomedia").unlink()
        run = self.run_ui(work, SONGS + ",0:9000", events=[(6.0, unhide)])
        self.assertEqual(self.updates(run), 3, run.log)

    def test_installing_the_decoder_reads_the_waiting_files(self):
        work = self.fresh("--empty", "--waiting", "3")
        installed = lambda: (work / "bin/flip-ffmpeg").write_bytes(b"decoder")
        run = self.run_ui(work, SONGS + ",0:9000", events=[(6.0, installed)])
        n = len(SONGS.split(","))
        self.assertIn("Music unavailable", run.texts(n))         # files wait for a decoder: not "No songs"
        self.assertEqual(self.updates(run), 3, run.log)

    def card(self, work, serial, mounted=True):
        devices = work / "dev"; devices.mkdir(exist_ok=True)
        image = devices / "mmcblk1p1"; image.unlink(missing_ok=True)
        subprocess.run(["mkfs.vfat", "-i", "%08x" % serial, "-C", str(image), "1024"], check=True, capture_output=True)
        (work / "mounts").write_text("36 25 179:1 / %s rw - vfat /dev/mmcblk1p1 rw\n" % (work / "card") if mounted else "")

    def saved_state(self, work, path, position, volume):
        info = os.lstat(path)
        (work / "mock/music-state").write_text("3\t0\t0\t\t%s\t%d\t%s\t%d\t%d\t%d\n" % (path, position, volume, info.st_ino, info.st_size, info.st_mtime_ns))

    def test_a_restore_waits_for_its_card(self):
        work = self.fresh()
        subprocess.run([sys.executable, "-B", str(support.HERE / "fixtures.py"), str(work / "mock"), str(work / "files"), "--card", str(work / "card"), "vfat:0badf00d"], check=True)
        song = next((work / "card").rglob("01 Card Song A.ogg"))
        self.saved_state(work, song, 42000, "vfat:0badf00d")
        self.card(work, 0x0badf00d, mounted=False)                # not there when the interface starts
        def insert():
            self.card(work, 0x0badf00d, mounted=True)
            update = work / "mock/flip-music-index.update"
            update.write_text(update.read_text().replace("\t0\t0\t0\n", "\t0\t1\t0\n"))   # the update publishes
            (work / "files/Music/inserted.txt").write_bytes(b"x")   # the event a real card brings (mount table)
        run = self.run_ui(work, MUSIC + ",0:9000", events=[(6.0, insert)], env={"FLIP_MUSIC_TEST_DEVICES": str(work / "dev")})
        n = len(MUSIC.split(","))
        self.assertNotIn("Card Song A", run.texts(n))             # waiting for its card
        self.assertIn("Card Song A", run.texts(-1))               # the card came: restored where it was
        second = self.run_ui(work, MUSIC + ",28:800,28:900", env={"FLIP_MUSIC_TEST_DEVICES": str(work / "dev")})
        self.assertEqual(second.plays(), [(42000, str(song))])

    def test_another_card_at_the_same_place_is_not_restored(self):
        work = self.fresh()
        subprocess.run([sys.executable, "-B", str(support.HERE / "fixtures.py"), str(work / "mock"), str(work / "files"), "--card", str(work / "card"), "vfat:0badf00d"], check=True)
        song = next((work / "card").rglob("01 Card Song A.ogg"))
        self.saved_state(work, song, 42000, "vfat:0badf00d")
        self.card(work, 0x12345678)                               # same mount point, same file, another card
        run = self.run_ui(work, MUSIC + ",0:3000", env={"FLIP_MUSIC_TEST_DEVICES": str(work / "dev")})
        self.assertNotIn("Card Song A", run.texts(-1))

    def replace(self, path):
        fresh = path.with_name(".replacement")
        fresh.write_bytes(b"a different file, same name")
        os.replace(fresh, path)

    def first_light(self, work):
        return next((work / "files/Music").rglob("03 First Light.mp3"))

    def test_options_refused_for_a_file_replaced_since_the_list(self):
        work = self.fresh(); self.replace(self.first_light(work))
        run = self.run_ui(work, SONGS + ",108,139:300,0:600")
        self.assertEqual(run.role("title", -1), "Songs")
        self.assertIn("File unavailable", run.toasts())

    def test_delete_never_reaches_a_replacement(self):
        work = self.fresh(); target = self.first_light(work)
        run = self.run_ui(work, SONGS + ",108,139:1500,108,108,108,28:900,139:900", events=[(5.5, lambda: self.replace(target))])
        self.assertTrue(target.exists())
        self.assertEqual(target.read_bytes(), b"a different file, same name")
        self.assertNotIn("Delete song?", [run.role("title", i) for i in range(len(run.states))])

    def test_the_shared_check_still_guards_the_open_confirmation(self):
        work = self.fresh(); target = self.first_light(work)
        run = self.run_ui(work, SONGS + ",108,139:900,108,108,108,28:1500,139:900", events=[(6.5, lambda: self.replace(target))])
        self.assertIn("Delete song?", [run.role("title", i) for i in range(len(run.states))])
        self.assertTrue(target.exists())                          # replaced after the dialog opened: "File changed"

    def test_share_and_details_check_the_same_file(self):
        for steps, unwanted in ((",108,28:900", None), (",108,108,28:900", "Details")):   # after Add to playlist
            work = self.fresh(); target = self.first_light(work)
            run = self.run_ui(work, SONGS + ",108,139:1500" + steps.replace(":900", ":300,0:600"), events=[(5.5, lambda: self.replace(target))])
            self.assertIn("File unavailable", run.toasts(), steps)
            self.assertIn(run.role("title", -1), ("Songs",), steps)

    def test_a_replaced_file_is_not_played(self):
        work = self.fresh(); self.replace(self.first_light(work))
        run = self.run_ui(work, SONGS + ",108,28:300,0:900")
        self.assertEqual(run.plays(), [])
        self.assertIn("File unavailable", run.toasts())
        work = self.fresh()
        glass = next((work / "files/Music").rglob("01 Glass Rain.mp3"))
        run = self.run_ui(work, NOW + ",106:1200", events=[(4.5, lambda: self.replace(glass))])
        played = [p for _, p in run.plays()]
        self.assertEqual(len(played), 2, run.log)
        self.assertFalse(played[1].endswith("Glass Rain.mp3"))    # the next one, not the replaced file

    def test_options_refused_after_a_card_swap(self):
        work = self.fresh()
        subprocess.run([sys.executable, "-B", str(support.HERE / "fixtures.py"), str(work / "mock"), str(work / "files"), "--card", str(work / "card"), "vfat:0badf00d"], check=True)
        self.card(work, 0x12345678)                               # the library read card 0badf00d; another is in
        run = self.run_ui(work, SONGS + ",139:300,0:600", env={"FLIP_MUSIC_TEST_DEVICES": str(work / "dev")})
        self.assertEqual(run.role("title", -1), "Songs")          # "Card Song A" sorts first
        self.assertIn("File unavailable", run.toasts())

    def test_an_interface_restart_saves_where_music_is(self):
        work = self.fresh()
        self.run_ui(work, NOW + ",0:5000")
        state = (work / "mock/music-state").read_text().split("\t")
        self.assertGreaterEqual(int(state[5]), 4000, state)     # not the place the stream began (0)


    # ---- controls on the audio session protocol; the screen follows only acknowledged answers
    def test_pause_changes_the_screen_only_when_answered(self):
        run = self.run_ui(self.fresh(), NOW + ",28:300,28:200,28:400,0:2000", env={"FLIPUI_MOCK_DELAY_MS": "1500"})
        n = len(NOW.split(","))
        self.assertEqual(run.role("soft-middle", n + 1), "Pause")             # asked, not answered: unchanged
        self.assertEqual(run.role("soft-middle", n + 3), "Pause")
        self.assertEqual(run.role("soft-middle", -1), "Play")                  # answered: paused
        self.assertEqual([c for _, c in run.controls()], ["stream-pause", "stream-stop"])    # keys while waiting: taken, not sent

    def test_a_stale_answer_means_the_stream_had_ended(self):
        work = self.fresh(); (work / "mock/flip-audio-control").write_text("SKIPPED stale\n")
        run = self.run_ui(work, NOW + ",0:2000,28:700,28:900")
        n = len(NOW.split(","))
        self.assertEqual(run.role("soft-middle", n + 2), "Play")              # shown stopped where it was
        plays = run.plays()
        self.assertEqual(len(plays), 2, run.log)                              # Play: a new stream from there
        self.assertTrue(1500 <= plays[1][0] <= 4500, plays)
        self.assertNotEqual(run.tokens()[0], run.tokens()[1])

    def test_a_failed_answer_keeps_the_screen_and_says_so(self):
        for reply in ("OKAY\n", "OK\nOK\n", "OK", ""):
            work = self.fresh(); (work / "mock/flip-audio-control").write_text(reply)
            run = self.run_ui(work, NOW + ",28:300,0:900")
            self.assertEqual(run.role("soft-middle", -1), "Pause", repr(reply))
            self.assertIn("Audio unavailable", run.toasts(), repr(reply))

    def test_the_now_playing_clock_stops_with_the_display_dark(self):
        """While Now playing is open and music plays, the clock timer runs; with the lid closed (main display dark) the
        interface must go back to sleeping between events: counted as the qemu process's voluntary context switches."""
        def switches(keys):
            work = self.fresh(); probe = work / "switches"
            def sample(name):
                pids = subprocess.run(["pgrep", "-n", "-f", "^qemu-arm " + str(BINARY)], capture_output=True, text=True).stdout.split()
                if pids:
                    status = Path("/proc/%s/status" % pids[0]).read_text()
                    with open(probe, "a") as f:
                        f.write("%s %s\n" % (name, [l.split()[1] for l in status.splitlines() if l.startswith("voluntary_ctxt_switches")][0]))
            self.run_ui(work, keys, events=[(9.0, lambda: sample("a")), (15.0, lambda: sample("b"))], seconds=17)
            values = dict(line.split() for line in probe.read_text().splitlines())
            return (int(values["b"]) - int(values["a"])) / 6.0
        dark_playing = switches(NOW + ",252=1:12000")
        dark_idle = switches("252=1:12000,0:4000")
        self.assertLess(dark_playing - dark_idle, 1.0, (dark_playing, dark_idle))   # the 2/s clock is not running


    # ---- controls against the real daemon (fake HAL) and the real helper and decoder
    @classmethod
    def real_tools(cls):
        if not hasattr(cls, "daemon_binary"):
            cls.tools = support.temporary("music-gui-tools-")
            cls.daemon_binary = support.build_daemon(cls.tools.name)
            cls.helper_binary = support.build_helper(cls.tools.name)
        return cls.daemon_binary, cls.helper_binary

    def real_run(self, keys, events=(), seconds=None):
        daemon_binary, helper = self.real_tools()
        work = self.fresh("--real-audio")
        (work / "volume").write_text("100\n")
        self.daemon = support.Daemon(daemon_binary, work)
        env = {"FLIP_AUDIO_SOCK": str(self.daemon.socket), "FLIP_MUSIC_HELPER": str(helper), "FLIP_FFMPEG": support.decoder(),
               "FLIP_AUDIO_NATIVE": "/bin/false", "PATH": os.environ["PATH"]}
        try:
            run = self.run_ui(work, keys, events=events, env=env, seconds=seconds)
        finally:
            if self.daemon.process.poll() is None:
                self.daemon.close()
        return run, work

    def test_real_pause_and_resume_follow_the_daemon(self):
        status = {}
        def ask(name):
            status[name] = self.daemon.request("status")
        n = len(NOW.split(","))
        base = 1.0 + harness.duration_ms(NOW) / 1000          # the key script starts about 1 s after the interface
        # NOW, wait 3 s, Pause, wait 3 s, (no-op), wait 3 s, Resume, wait 3 s: one daemon sample in the middle of each
        run, _ = self.real_run(NOW + ",0:3000,28:3000,0:3000,28:3000,0:2000",
                               events=[(base + 1.5, lambda: ask("playing")), (base + 4.6, lambda: ask("paused")),
                                       (base + 10.8, lambda: ask("resumed"))])
        self.assertIn(b"paused=0", status["playing"]); self.assertNotIn(b"generation=0", status["playing"])
        self.assertIn(b"generation=0", status["paused"])                      # a paused song does not hold the output
        self.assertNotIn(b"generation=0", status["resumed"]); self.assertIn(b"paused=0", status["resumed"])
        self.assertEqual(run.role("soft-middle", n + 2), "Play")
        self.assertEqual(run.role("soft-middle", -1), "Pause")

    def test_real_an_alert_keeps_the_speaker_and_music_waits(self):
        wav = self.store.name + "/alert.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=12", "-ar", "48000", "-ac", "1", wav], check=True)
        holder = {}
        def alert():
            s = self.daemon.connect(); support.send(s, "alert %s" % wav); holder["alert"] = s
        run, _ = self.real_run(NOW + ",0:2000,106:1500,0:3000", events=[(6.5, alert)])
        self.assertEqual(run.role("soft-middle", -1), "Play")                  # Next was refused: waiting, paused
        self.assertNotIn("Playback unavailable", run.toasts())                # quietly: the alert is on screen
        holder["alert"].close()

    def test_real_a_daemon_restart_ends_the_song_and_play_starts_again(self):
        daemon_binary, _ = self.real_tools()
        def restart():
            self.daemon.process.kill(); self.daemon.process.wait()
            self.daemon = support.Daemon(daemon_binary, self.daemon.directory)
        n = len(NOW.split(","))
        run, _ = self.real_run(NOW + ",0:3000,0:1500,28:2000", events=[(6.5, restart)])
        self.assertEqual(run.role("soft-middle", n + 1), "Play")              # ended: shown stopped, nothing resumes by itself
        self.assertIn("Playback unavailable", run.toasts())
        self.assertEqual(run.role("soft-middle", -1), "Pause")                # Play: a new stream on the new daemon


if __name__ == "__main__":
    unittest.main()
