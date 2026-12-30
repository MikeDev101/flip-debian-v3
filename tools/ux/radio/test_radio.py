#!/usr/bin/python3 -B
"""Radio on the host: the station directory's helper (flip-stations, a local synthetic directory) and the Radio app in
the built interface (ARM, qemu-arm, tools/ux/music/test_gui.py's fixtures and readers), the last test with the real
flip-music, audio daemon (fake HAL) and FFmpeg on a local synthetic station.

    python3 -B tools/ux/radio/test_radio.py [-v]       MUSIC_GUI_BINARY=<flip-ui> (default: built from this tree)"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "music"))
import music_test_support as support
import test_gui as music
import test_stream

RADIO = "28:600,105:400,6,28:700"              # Menu, its second page, the fifth tile there
MINE, POPULAR, FIND, ADD = RADIO + ",28:800", RADIO + ",108,28:800", RADIO + ",108,108,28:600", RADIO + ",108,108,108,28:600"
FOUND = "http://one.example/live\tHarbor FM\tFrance, 128 kbps\nhttp://two.example/live\tNight Signal\tCanada\n"


class Directory(BaseHTTPRequestHandler):
    def log_message(self, *_): pass

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("User-Agent")))
        status, body = self.server.answer
        self.send_response(status); self.end_headers(); self.wfile.write(body)


class Helper(unittest.TestCase):
    """flip-stations against synthetic directories."""
    def serve(self, status, body):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Directory); server.daemon_threads = True
        server.answer, server.seen = (status, body if isinstance(body, bytes) else json.dumps(body).encode()), []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return server

    def ask(self, *arguments, servers):
        addresses = " ".join(s if isinstance(s, str) else "http://127.0.0.1:%d" % s.server_port for s in servers)
        done = subprocess.run([sys.executable, "-B", str(HERE / "flip-stations"), *arguments], capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, FLIP_STATIONS_SERVERS=addresses))
        return done.returncode, done.stdout

    def test_rows(self):
        good = {"url": "http://a.example/x.pls", "url_resolved": "http://a.example/live", "name": " Radio\tCafé \n One ", "codec": "MP3",
                "bitrate": 128, "country": "France", "countrycode": "FR", "hls": 0}
        server = self.serve(200, [good, dict(good, name="Same address"), dict(good, url_resolved="http://b.example/", codec="AAC"),
                                  dict(good, url_resolved="http://c.example/", hls=1), dict(good, url_resolved="rtsp://d.example/"),
                                  dict(good, url_resolved="http://e.example/a b"), dict(good, url_resolved="http://f.example/", name=" "), "junk", None,
                                  dict(good, url_resolved="", url="https://g.example/", name="Plain", bitrate=0, country="The United States Of America", countrycode="US"),
                                  dict(good, url_resolved="http://h.example/", name=None), dict(good, url_resolved="http://i.example/", name="No place", country=None, countrycode=None)])
        status, out = self.ask("search", "Café & co", servers=[server])
        self.assertEqual((status, out), (0, "http://a.example/live\tRadio Café One\tFrance, 128 kbps\nhttp://b.example/\tRadio Café One\tFrance, AAC, 128 kbps\n"
                                            "http://c.example/\tRadio Café One\tFrance, 128 kbps\nhttps://g.example/\tPlain\tUnited States\n"
                                            "http://i.example/\tNo place\t128 kbps\n"))
        path, agent = server.seen[0]; query = parse_qs(urlparse(path).query)
        self.assertEqual((query["name"], "codec" in query, query["hidebroken"]), (["Café & co"], False, ["true"]))
        self.assertEqual(agent, "flip-radio/1.0")
        self.assertEqual(self.ask("popular", servers=[server])[0], 0); self.assertNotIn("name=", server.seen[1][0])

    def test_bounds_and_none_found(self):
        many = [{"url_resolved": "http://s.example/%d" % i, "name": "S%d" % i, "codec": "MP3"} for i in range(200)]
        self.assertEqual(len(self.ask("popular", servers=[self.serve(200, many)])[1].splitlines()), 40)
        self.assertEqual(self.ask("search", "x", servers=[self.serve(200, [])]), (0, ""))

    def test_a_server_that_fails_is_passed_over(self):
        good = self.serve(200, [{"url_resolved": "http://a.example/", "name": "A", "codec": "MP3"}])
        bad = [self.serve(503, b""), self.serve(200, b"<html>portal</html>"), self.serve(200, {"error": 1}), "http://127.0.0.1:9"]
        self.assertEqual(self.ask("popular", servers=[*bad, good]), (0, "http://a.example/\tA\t\n"))
        self.assertEqual(self.ask("popular", servers=bad), (1, ""))

    def test_usage(self):
        for arguments in ((), ("search",), ("search", " "), ("popular", "x"), ("else",)):
            self.assertEqual(self.ask(*arguments, servers=["http://127.0.0.1:9"])[0], 64)


class Radio(unittest.TestCase):
    """The app. Playback is simulated unless a test says real."""
    tearDownClass = classmethod(music.Gui.tearDownClass.__func__)
    real_tools = classmethod(music.Gui.real_tools.__func__)
    run_ui, assertScreen = music.Gui.run_ui, music.Gui.assertScreen

    @classmethod
    def setUpClass(cls):
        music.Gui.setUpClass.__func__(cls); music.Gui.counter = 0

    def fresh(self, live="STATION Harbor FM of Port\nTITLE Test Artist - First Tune\n", saved=None, found=FOUND):
        work = music.Gui.fresh(self); mock = work / "mock"
        (mock / "flip-ffmpeg-live").write_text(""); (mock / "flip-music.live").write_text(live)
        for word in ("popular", "search"): (mock / ("flip-stations." + word)).write_text(found)
        if saved is not None: (mock / "stations").write_text(saved)
        return work

    def saved(self, work): return (work / "mock/stations").read_text().splitlines()
    def joined(self, run): return [line.split()[-1] for line in run.log if line.startswith("flip-music live ")]

    def test_play_pause_change_station_and_go_home(self):
        work = self.fresh(saved=FOUND)
        run = self.run_ui(work, MINE + ",28:1200,28:700,28:900,106:1000,158:700,158:700")
        k = len(MINE.split(","))
        self.assertEqual(run.status, 0)
        self.assertScreen(run, k, "My stations", "Harbor FM", "France, 128 kbps", "Night Signal")
        self.assertScreen(run, k + 1, "Now playing", "Harbor FM", "Test Artist - First Tune", "Live")
        self.assertEqual((run.role("soft-left", k + 1), run.role("soft-middle", k + 1)), ("Options", "Pause"))
        self.assertScreen(run, k + 2, "Now playing", "Harbor FM", "Paused"); self.assertEqual(run.role("soft-middle", k + 2), "Play")
        self.assertNotIn("Test Artist - First Tune", run.texts(k + 2))          # what it played is not what it plays now
        self.assertScreen(run, k + 3, "Now playing", "Live")
        self.assertScreen(run, k + 4, "Now playing", "Night Signal")
        self.assertScreen(run, k + 6, "Radio", "Night Signal", "Test Artist - First Tune", "My stations", "Popular stations", "Find stations", "Add station")
        self.assertEqual(self.joined(run), ["http://one.example/live"] * 2 + ["http://two.example/live"])
        self.assertEqual({control for line in run.log if "flip-audio-control" in line for control in [line.split()[-1]]}, {"stream-stop"})   # never a paused stream

    def test_save_rename_and_remove(self):
        work = self.fresh()
        run = self.run_ui(work, POPULAR + ",108,139:600,28:900")                 # Night Signal: Save
        self.assertIn("Saved", run.toasts())
        self.assertEqual([line.split("\t")[1] for line in self.saved(work)], ["FIP", "SomaFM Groove Salad", "Radio Paradise", "Night Signal"])
        run = self.run_ui(work, MINE + ",139:600,108,28:700,14:200,14:200,14:200,2:600,28:900")      # FIP: Rename
        self.assertScreen(run, -1, "My stations"); renamed = self.saved(work)[0].split("\t")
        self.assertNotIn(renamed[1], ("", "FIP")); self.assertEqual(renamed[2], "France, 128 kbps"); self.assertIn(renamed[1], run.texts())
        for _ in range(4): run = self.run_ui(work, MINE + ",139:600,108,108,28:900")
        self.assertIn("Removed", run.toasts()); self.assertScreen(run, -1, "My stations", "No stations")
        self.assertEqual(self.saved(work), [])                                    # and stays empty: the first ones do not come back
        self.assertScreen(self.run_ui(work, MINE), -1, "My stations", "No stations")

    def test_stop(self):
        run = self.run_ui(self.fresh(), POPULAR + ",28:900,139:600,28:900,158:600")    # Now playing: Options, Stop
        self.assertScreen(run, -1, "Radio"); self.assertNotIn("Night Signal", run.texts())
        self.assertIn("stream-stop", " ".join(run.log))

    def test_an_added_address_plays_and_takes_the_stations_name(self):
        work = self.fresh()
        run = self.run_ui(work, ADD + ",3:1500,2:1500,3:300,3:1500,28:1500")      # "a.b"
        self.assertScreen(run, -1, "Now playing", "Harbor FM of Port")
        self.assertEqual(self.joined(run), ["http://a.b"]); self.assertEqual(self.saved(work)[-1], "http://a.b\tHarbor FM of Port\t")
        again = self.run_ui(work, ADD + ",3:1500,2:1500,3:300,3:1500,28:1500")
        self.assertEqual(self.joined(again), ["http://a.b"]); self.assertEqual(len(self.saved(work)), 4)
        refused = self.run_ui(work, ADD + ",2:1500,28:900")                       # "."
        self.assertEqual(refused.role("title"), "Add station")

    def test_find(self):
        run = self.run_ui(self.fresh(), FIND + ",3:300,28:1200")
        self.assertIn("flip-stations search", "\n".join(run.log)); self.assertScreen(run, -1, run.role("title"), "Harbor FM", "Night Signal")
        nothing = self.run_ui(self.fresh(found=""), FIND + ",3:300,28:1200"); self.assertIn("No stations", nothing.texts())

    def test_the_directory_does_not_answer(self):
        work = self.fresh(found="#exit 1\n")
        run = self.run_ui(work, POPULAR + ",28:800"); k = len(POPULAR.split(","))
        self.assertScreen(run, k, "Popular stations", "Stations unavailable"); self.assertEqual(run.role("soft-middle", k), "Retry")
        self.assertEqual(sum(line == "flip-stations popular" for line in run.log), 2)
        gone = self.run_ui(self.fresh(found="#hang\n"), POPULAR + ",158:800")     # left while it loads
        self.assertEqual(gone.status, 0); self.assertScreen(gone, -1, "Radio")

    def test_a_station_that_does_not_play(self):
        run = self.run_ui(self.fresh(live="#exit 3\n"), MINE + ",28:1200")
        self.assertIn("Station unavailable", run.toasts()); self.assertScreen(run, -1, "Now playing", "FIP"); self.assertEqual(run.role("soft-middle"), "Play")
        self.assertEqual(len(self.joined(run)), 1)                               # never another station instead

    def test_a_call_takes_the_speaker_and_the_station_is_joined_again(self):
        run = self.run_ui(self.fresh(), MINE + ",28:1200,0:9000", seconds=15,
                          events=[(8.0, '+FLIPCALL: 4,1,1,"+15550100100"'), (10.5, "+FLIPCALL: idle")])
        self.assertEqual(len(self.joined(run)), 2, run.log); self.assertScreen(run, -1, "Now playing", "Live")

    def test_the_songs_place_is_kept_and_music_shows_the_station(self):
        work = self.fresh()
        self.run_ui(work, music.NOW + ",0:1500"); before = (work / "mock/music-state").read_text().split("\t")
        self.run_ui(work, MINE + ",28:1200")
        after = (work / "mock/music-state").read_text().split("\t"); self.assertEqual(before[4], after[4])
        run = self.run_ui(work, MINE + ",28:1200,116=1:60,116=0:900," + music.MUSIC)
        self.assertScreen(run, -1, "Music", "FIP", "Songs")

    def test_no_receiver_no_app(self):
        work = self.fresh(); (work / "mock/flip-ffmpeg-live").unlink()
        self.assertNotIn("Radio", self.run_ui(work, "28:600,105:600").texts())

    def test_real_station(self):
        daemon_binary, helper = self.real_tools()
        server = ThreadingHTTPServer(("127.0.0.1", 0), test_stream.Station); server.daemon_threads = True
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        server.seen, server.release = [], threading.Event(); self.addCleanup(server.release.set)
        server.sound = support.synth(self.store.name, "station.mp3", 60, support.FORMATS["mp3"][1]).read_bytes()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        work = self.fresh(saved="http://127.0.0.1:%d/live/plain\tTest\t\n" % server.server_port); (work / "volume").write_text("100\n")
        daemon = support.Daemon(daemon_binary, work); status = {}
        def ask(name): status[name] = daemon.request("status")
        base = 1.0 + music.harness.duration_ms(MINE) / 1000
        try:
            run = self.run_ui(work, MINE + ",28:4000,28:3000,28:4000", events=[(base + 3, lambda: ask("playing")), (base + 5.8, lambda: ask("paused")), (base + 10, lambda: ask("again"))],
                              env={"FLIP_AUDIO_SOCK": str(daemon.socket), "FLIP_MUSIC_HELPER": str(helper), "FLIP_FFMPEG_LIVE": shutil.which("ffmpeg"),
                                   "FLIP_AUDIO_NATIVE": "/bin/false", "PATH": os.environ["PATH"]})
        finally:
            daemon.close()
        k = len(MINE.split(","))
        self.assertScreen(run, k + 1, "Now playing", "Test", "Test Artist - First Tune", "Live")
        self.assertScreen(run, k + 2, "Now playing", "Paused"); self.assertScreen(run, k + 3, "Now playing", "Live")
        self.assertNotIn(b"generation=0", status["playing"]); self.assertIn(b"generation=0", status["paused"]); self.assertNotIn(b"generation=0", status["again"])
        self.assertEqual(len(server.seen), 2)


if __name__ == "__main__":
    unittest.main()
