#!/usr/bin/python3 -B
"""The music library index (flip-music-index) on the host, with the phone's ARM flip-ffmpeg under qemu-user and
synthetic files only: tags and lengths, exclusions, incremental updates (add, rename, touch, delete), a microSD card
unmounted and mounted again, unreadable files, atomic publication, two updates at once, and its cost.

    python3 -B tools/ux/music/test_index.py [-v]        MUSIC_INDEX=<other flip-music-index> for must-fail runs"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import music_test_support as support

INDEX = Path(os.environ.get("MUSIC_INDEX", support.HERE / "flip-music-index"))


def unescape(data):
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == 0x5c and i + 1 < len(data):
            out += {0x6e: b"\n", 0x72: b"\r", 0x74: b"\t"}.get(data[i + 1], bytes([data[i + 1]])); i += 2
        else:
            out.append(data[i]); i += 1
    return bytes(out)


FIELDS = ("path", "title", "artist", "album", "album_artist", "track", "duration", "picture", "added", "volume", "ino", "size",
          "mtime", "state")


class Index(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = support.temporary("music-index-fixtures-")
        store = Path(cls.store.name)
        cls.files = {}
        for name, (extension, codec) in support.FORMATS.items():
            cls.files[name] = support.synth(store, name + extension, 2.5, codec,
                                            {"title": "Tone %s" % name, "artist": "Synthetic Artist", "album": "Test Album", "track": "3/9"})
        cls.files["unicode"] = support.synth(store, "u.mp3", 1, support.FORMATS["mp3"][1],
                                             {"title": "Ünïcödé — שלום 音楽", "artist": "Ärtist\twith tab", "album": ""})
        cls.files["untagged"] = support.synth(store, "untagged.ogg", 1, support.FORMATS["vorbis"][1])

    @classmethod
    def tearDownClass(cls):
        cls.store.cleanup()

    def setUp(self):
        self.tmp = support.temporary("music-index-")
        base = Path(self.tmp.name)
        self.phone, self.card, self.library = base / "phone", base / "card", base / "lib/library.tsv"
        self.phone.mkdir(); self.card.mkdir()
        self.mounts = base / "mountinfo"
        self.devices = base / "dev"; self.devices.mkdir()
        self.card_image(0x1a2b3c4d)
        self.mount_card(True)
        self.env = dict(os.environ, FLIP_MEDIA_ROOT=str(self.phone), FLIP_FILE_MOUNTS=str(self.mounts), FLIP_MUSIC_TEST_DEVICES=str(self.devices),
                        FLIP_FFMPEG=support.decoder(), FLIP_MUSIC_LIBRARY=str(self.library))

    def tearDown(self):
        self.tmp.cleanup()

    def card_image(self, serial, kind="vfat"):
        """The card's file system as the indexer reads it: a real image (mkfs) standing for /dev/mmcblk1p1."""
        image = self.devices / "mmcblk1p1"
        image.unlink(missing_ok=True)
        if kind == "vfat":
            subprocess.run(["mkfs.vfat", "-i", "%08x" % serial, "-C", str(image), "1024"], check=True, capture_output=True)
        elif kind == "ext4":
            subprocess.run(["truncate", "-s", "2M", str(image)], check=True)
            subprocess.run(["mkfs.ext4", "-q", "-U", serial, str(image)], check=True, capture_output=True)
        else:
            subprocess.run(["truncate", "-s", "16M", str(image)], check=True)
            subprocess.run(["mkfs.exfat", "-q", str(image)], check=True, capture_output=True)
        self.card_type = kind

    def mount_card(self, mounted):
        line = "36 25 179:1 / %s rw,relatime - %s /dev/mmcblk1p1 rw\n" % (str(self.card).replace(" ", "\\040"), getattr(self, "card_type", "vfat"))
        self.mounts.write_text("22 1 179:30 / / rw - ext4 /dev/mmcblk0p30 rw\n" + (line if mounted else ""))

    def put(self, name, where):
        where.mkdir(parents=True, exist_ok=True)
        target = where / self.files[name].name
        shutil.copy(self.files[name], target)
        return target

    def update(self, expect_status=0):
        done = subprocess.run([sys.executable, "-B", str(INDEX), "update"], env=self.env, capture_output=True, timeout=300)
        self.assertEqual(done.returncode, expect_status, done.stderr)
        lines = done.stdout.split(b"\n")
        ok = [l.split(b"\t") for l in lines if l.startswith(b"OK\t")]
        self.assertEqual(len(ok), 1 if not expect_status else 0, lines)
        dirs = [os.fsdecode(unescape(l[2:])) for l in lines if l.startswith(b"D\t")]
        self.last_output = lines
        return (dict(songs=int(ok[0][1]), read=int(ok[0][2]), published=int(ok[0][3]), waiting=int(ok[0][4]), dirs=dirs) if ok else None)

    def header(self):
        lines = self.library.read_bytes().split(b"\n")
        self.assertEqual(lines[0], b"#flip-music 3")
        decoder = [l[9:].decode() for l in lines if l.startswith(b"#decoder\t")]
        volumes = [tuple(os.fsdecode(unescape(f)) for f in l.split(b"\t")[1:]) for l in lines if l.startswith(b"#volume\t")]
        return decoder[0], volumes

    def rows(self, by_volume=False):
        lines = self.library.read_bytes().split(b"\n")
        self.assertEqual(lines[0], b"#flip-music 3")
        out = {}
        for line in lines[1:]:
            if not line or line.startswith(b"#"):
                continue
            fields = [unescape(f) for f in line.split(b"\t")]
            self.assertEqual(len(fields), 14, line)
            row = dict(zip(FIELDS, [os.fsdecode(fields[0])] + [os.fsdecode(f) if i == 6 else f.decode("utf-8") for i, f in enumerate(fields[1:])]))
            out[(row["volume"], row["path"]) if by_volume else row["path"]] = row
        return out

    def test_tags_and_lengths_of_every_format(self):
        paths = {name: self.put(name, self.phone / "Music") for name in self.files}
        result = self.update()
        rows = self.rows()
        flac_native = "flac" in os.environ.get("MUSIC_FFMPEG", "")
        for name, path in paths.items():
            row = rows[str(path)]
            if name == "flac" and not flac_native:
                self.assertEqual(row["state"], "bad")      # the phone's decoder has no FLAC demuxer (see README)
                continue
            self.assertEqual(row["state"], "ok", name)
            if name in support.FORMATS:
                self.assertEqual((row["title"], row["artist"], row["album"], row["track"]), ("Tone " + name, "Synthetic Artist", "Test Album", "3"), name)
                self.assertLess(abs(int(row["duration"]) - 2500), 100, (name, row["duration"]))
        self.assertEqual(rows[str(paths["unicode"])]["title"], "Ünïcödé — שלום 音楽")
        self.assertEqual(rows[str(paths["unicode"])]["artist"], "Ärtist with tab")   # a tab in a tag never splits a row
        self.assertEqual((rows[str(paths["untagged"])]["title"], rows[str(paths["untagged"])]["artist"]), ("", ""))
        self.assertEqual(result["songs"], len(paths) - (0 if flac_native else 1))
        self.assertEqual(result["read"], len(paths))

    def test_names_with_tabs_and_newlines_keep_one_row_each(self):
        odd = self.phone / "Music" / "tab\there" / "new\nline\\back.mp3"
        odd.parent.mkdir(parents=True)
        shutil.copy(self.files["mp3"], odd)
        plain = self.put("vorbis", self.phone / "Music")
        result = self.update()
        self.assertEqual(result["songs"], 2)
        rows = self.rows()                                  # every line still has exactly ten fields
        self.assertEqual(rows[str(odd)]["title"], "Tone mp3")
        self.assertEqual(rows[str(odd)]["state"], "ok")
        self.assertIn(str(odd.parent), result["dirs"])
        self.assertEqual(rows[str(plain)]["state"], "ok")

    def test_what_is_not_music(self):
        music = self.phone / "Music"
        kept = self.put("mp3", music)
        for folder in ("Recordings", "Ringtones", "notifications", "Alarms", ".hidden", "Quiet"):
            self.put("vorbis", self.phone / folder)
        (self.phone / "Quiet/.nomedia").write_text("")
        shutil.copy(self.files["mp3"], music / ".hidden.mp3")
        (music / "notes.txt").write_text("x")
        (music / "link.mp3").symlink_to(kept)
        huge = music / "huge.wav"
        with open(huge, "wb") as f:
            f.truncate(513 * 1024 * 1024)                  # sparse: costs nothing on disk
        result = self.update()
        self.assertEqual(list(self.rows()), [str(kept)])
        self.assertEqual(result["read"], 1)
        # the .nomedia folder is watched (so that removing .nomedia is seen), not read
        self.assertEqual(sorted(result["dirs"]), sorted([str(self.phone), str(music), str(self.card), str(self.phone / "Quiet")]))

    def test_only_changes_are_read(self):
        music = self.phone / "Music"
        first = self.put("mp3", music); self.put("aac", music)
        self.assertEqual(self.update()["read"], 2)
        published = self.library.stat()
        again = self.update()
        self.assertEqual((again["read"], again["published"]), (0, 0))
        self.assertEqual(self.library.stat().st_mtime_ns, published.st_mtime_ns)   # nothing changed: nothing written
        self.put("vorbis", music)
        self.assertEqual(self.update()["read"], 1)
        renamed = music / "Sub" / "renamed.mp3"; renamed.parent.mkdir()
        first.rename(renamed)                              # a rename or move: the same file, not read again
        result = self.update()
        self.assertEqual((result["read"], result["published"]), (0, 1))
        rows = self.rows()
        self.assertNotIn(str(first), rows); self.assertEqual(rows[str(renamed)]["title"], "Tone mp3")
        os.utime(renamed, ns=(time.time_ns(), time.time_ns() + 10**9))          # changed in place: read again
        self.assertEqual(self.update()["read"], 1)
        renamed.unlink()
        result = self.update()
        self.assertEqual((result["songs"], result["read"], result["published"]), (2, 0, 1))
        self.assertNotIn(str(renamed), self.rows())

    def test_microsd_unmounted_and_mounted_again(self):
        on_card = self.put("vorbis", self.card / "Albums")
        self.put("mp3", self.phone / "Music")
        self.assertEqual(self.update()["songs"], 2)
        self.mount_card(False)
        result = self.update()
        self.assertEqual((result["songs"], result["read"]), (1, 0))
        self.assertEqual(self.rows()[str(on_card)]["state"], "away")             # not listed, kept for the return
        self.assertNotIn(str(self.card), result["dirs"])
        self.mount_card(True)
        result = self.update()
        self.assertEqual((result["songs"], result["read"]), (2, 0))             # back without reading it again
        self.assertEqual(self.rows()[str(on_card)]["state"], "ok")

    def test_unreadable_files_never_stop_the_others(self):
        music = self.phone / "Music"
        names = []
        for i in range(20):                                 # more than one decoder run (16 files each)
            if i in (3, 11, 17):
                path = music / ("%02d-broken.mp3" % i); path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"\xff\xfb" + os.urandom(2000) if i != 11 else b"")
            else:
                path = music / ("%02d.ogg" % i); path.parent.mkdir(exist_ok=True); shutil.copy(self.files["vorbis"], path)
            names.append(path)
        result = self.update()
        rows = self.rows()
        for i, path in enumerate(names):
            self.assertEqual(rows[str(path)]["state"], "bad" if i in (3, 11, 17) else "ok", path.name)
        self.assertEqual(result["songs"], 17)
        self.assertEqual(self.update()["read"], 0)        # a bad file is not read again until it changes
        shutil.copy(self.files["mp3"], names[3])
        self.assertEqual(self.update()["read"], 1)
        self.assertEqual(self.rows()[str(names[3])]["state"], "ok")

    def test_a_decoder_that_crashes_or_is_missing(self):
        self.put("mp3", self.phone / "Music")
        fake = Path(self.tmp.name) / "crash"
        fake.write_text("#!/bin/sh\nkill -SEGV $$\n"); fake.chmod(0o755)
        self.env["FLIP_FFMPEG"] = str(fake)
        result = self.update()
        self.assertEqual((result["songs"], result["waiting"]), (0, 0))     # a decoder that runs and crashes: its verdict
        self.env["FLIP_FFMPEG"] = str(Path(self.tmp.name) / "absent")
        result = self.update()
        self.assertEqual((result["songs"], result["waiting"]), (0, 0))     # still judged by the crashing one: kept

    def test_publication_is_atomic_and_failure_keeps_the_last_library(self):
        self.put("mp3", self.phone / "Music")
        self.update()
        before = self.library.read_bytes()
        self.put("aac", self.phone / "Music")
        self.library.parent.chmod(0o500)                    # the folder cannot take the new file
        try:
            done = subprocess.run([sys.executable, "-B", str(INDEX), "update"], env=self.env, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 1)
            self.assertEqual(done.stderr.strip().split(":")[0], "Library unavailable")
            self.assertEqual(self.library.read_bytes(), before)
        finally:
            self.library.parent.chmod(0o700)
        self.assertEqual(self.update()["songs"], 2)
        self.assertEqual(sorted(p.name for p in self.library.parent.iterdir()), [".library.lock", "library.tsv"])
        self.assertEqual(self.library.stat().st_mode & 0o777, 0o600)

    def test_two_updates_at_once(self):
        for i in range(6):
            shutil.copy(self.files["mp3"], (self.phone / ("%d.mp3" % i)))
        results = []
        threads = [threading.Thread(target=lambda: results.append(subprocess.run([sys.executable, "-B", str(INDEX), "update"],
                   env=self.env, capture_output=True, text=True, timeout=300))) for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual([r.returncode for r in results], [0, 0])
        reads = sorted(int(r.stdout.splitlines()[-1].split("\t")[2]) for r in results)
        self.assertEqual(reads, [0, 6])                     # the second waited, then found nothing new
        self.assertEqual(len(self.rows()), 6)

    def test_a_long_first_index_cut_short_keeps_what_it_read(self):
        for i in range(10):
            shutil.copy(self.files["vorbis"], self.phone / ("%02d.ogg" % i))
        slow = Path(self.tmp.name) / "slow-decoder"
        # the decoder works for the first runs, then the run is cut (killed) before it ends
        slow.write_text("#!/bin/sh\ncount=$(cat %s/runs 2>/dev/null || echo 0); echo $((count+1)) > %s/runs\n"
                        "[ $count -ge 2 ] && kill -KILL $PPID\nexec %s \"$@\"\n" % (self.tmp.name, self.tmp.name, support.decoder()))
        slow.chmod(0o755)
        self.env.update(FLIP_FFMPEG=str(slow), FLIP_MUSIC_INDEX_PROGRESS="2")
        done = subprocess.run([sys.executable, "-B", str(INDEX), "update"], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0)                   # killed in the middle
        kept = [r for r in self.rows().values() if r["state"] == "ok"]
        self.assertEqual(len(kept), 2)                            # two runs of one file each were published
        self.env["FLIP_FFMPEG"] = support.decoder()
        result = self.update()
        self.assertEqual((result["songs"], result["read"]), (10, 8))   # the next run reads only the rest

    # ---- decoder identity, exact names, watch before read, .nomedia, volume identity
    def test_no_decoder_judges_nothing_and_installing_one_reads_the_waiting_files(self):
        wav = self.put("wav", self.phone / "Music")
        self.env["FLIP_FFMPEG"] = str(Path(self.tmp.name) / "not-installed-yet")
        result = self.update()
        self.assertEqual((result["songs"], result["read"], result["waiting"]), (0, 0, 1))
        self.assertNotIn(str(wav), self.rows())                       # nothing recorded against it
        self.assertEqual(self.header()[0], "absent")
        self.assertIn(b"F\t" + os.fsencode(self.env["FLIP_FFMPEG"]), self.last_output)   # its arrival is watched
        broken = Path(self.tmp.name) / "broken-decoder"          # there, but it cannot be started
        broken.write_text("#!/nonexistent/interpreter\n"); broken.chmod(0o755)
        self.env["FLIP_FFMPEG"] = str(broken)
        result = self.update()
        self.assertEqual((result["songs"], result["read"], result["waiting"]), (0, 0, 1))
        self.assertNotIn(str(wav), self.rows())
        self.env["FLIP_FFMPEG"] = support.decoder()
        result = self.update()
        self.assertEqual((result["songs"], result["read"], result["waiting"]), (1, 1, 0))
        self.assertEqual(self.rows()[str(wav)]["state"], "ok")

    def test_a_new_decoder_reads_again_what_the_old_one_could_not(self):
        wav, ogg = self.put("wav", self.phone / "Music"), self.put("vorbis", self.phone / "Music")
        picky = Path(self.tmp.name) / "picky"                 # a decoder without WAV: says it cannot open .wav
        # the file is a descriptor (-fd N -i fd:): what it is opened on says which file it is
        picky.write_text("#!/bin/sh\nfor a; do [ \"$fd\" = 1 ] && case $(readlink /proc/$$/fd/$a) in *.wav)\n"
                         "echo \"Error opening input file fd:.\" >&2; exit 1;; esac; fd=; [ \"$a\" = -fd ] && fd=1; done\n"
                         "exec %s \"$@\"\n" % support.decoder())
        picky.chmod(0o755)
        self.env["FLIP_FFMPEG"] = str(picky)
        self.update()
        self.assertEqual((self.rows()[str(wav)]["state"], self.rows()[str(ogg)]["state"]), ("bad", "ok"))
        self.assertEqual(self.update()["read"], 0)              # the same decoder: not read again
        whole = Path(self.tmp.name) / "whole"
        whole.write_text("#!/bin/sh\nexec %s \"$@\"\n" % support.decoder()); whole.chmod(0o755)
        self.env["FLIP_FFMPEG"] = str(whole)                  # another decoder: the bad file is read again
        result = self.update()
        self.assertEqual((result["read"], result["songs"]), (1, 2))
        self.assertEqual(self.rows()[str(wav)]["state"], "ok")

    def test_names_that_are_not_utf8_keep_their_bytes(self):
        folder = os.path.join(os.fsencode(str(self.phone)), b"Music", b"caf\xe9")
        os.makedirs(folder)
        name = os.path.join(folder, b"\xff song \xfe.mp3")
        shutil.copy(self.files["mp3"], name)
        result = self.update()
        self.assertEqual(result["songs"], 1)
        data = self.library.read_bytes()
        self.assertIn(name, data)                               # exact bytes, not replaced
        rows = self.rows()
        self.assertEqual(os.fsencode(next(iter(rows))), name)
        self.assertIn(folder, [os.fsencode(d) for d in result["dirs"]])

    def test_watch_lines_come_before_any_file_is_read(self):
        for i in range(3):
            shutil.copy(self.files["mp3"], self.phone / ("%d.mp3" % i))
        slow = Path(self.tmp.name) / "slow"
        slow.write_text("#!/bin/sh\nsleep 3\nexec %s \"$@\"\n" % support.decoder()); slow.chmod(0o755)
        self.env["FLIP_FFMPEG"] = str(slow)
        started = time.monotonic()
        process = subprocess.Popen([sys.executable, "-B", str(INDEX), "update"], env=self.env, stdout=subprocess.PIPE)
        seen = []
        while True:
            line = process.stdout.readline()
            seen.append(line)
            if line.startswith(b"F\t") or not line:
                break
        elapsed = time.monotonic() - started
        self.assertTrue(any(l.startswith(b"D\t") for l in seen))
        self.assertLess(elapsed, 2.0)                           # before the 3 s decoder start
        self.assertIsNone(process.poll())                       # still reading
        rest = process.communicate(timeout=120)[0]
        self.assertIn(b"OK\t3\t3\t1\t0", rest)

    def test_the_volume_decides_not_the_mount_point(self):
        track = self.put("vorbis", self.card / "Albums")
        result = self.update()
        volume = self.header()[1]
        self.assertIn(("vfat:1a2b3c4d", str(self.card)), volume)
        self.assertEqual(result["read"], 1)
        self.card_image(0x55667788)                           # another card at the same place, same file identity
        result = self.update()
        self.assertEqual(result["read"], 1)                    # not the other card's cache: read
        rows = self.rows(by_volume=True)
        self.assertEqual(rows[("vfat:1a2b3c4d", str(track))]["state"], "away")
        self.assertEqual(rows[("vfat:55667788", str(track))]["state"], "ok")
        self.card_image(0x1a2b3c4d)                           # the first card again: its rows, nothing read
        result = self.update()
        self.assertEqual(result["read"], 0)
        self.assertEqual(self.rows(by_volume=True)[("vfat:1a2b3c4d", str(track))]["state"], "ok")

    def test_volume_identity_of_each_file_system(self):
        self.put("vorbis", self.card / "x")
        self.card_image("0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "ext4"); self.mount_card(True)
        self.update()
        self.assertIn(("ext:0f1e2d3c4b5a69788796a5b4c3d2e1f0", str(self.card)), self.header()[1])
        self.card_image(0, "exfat"); self.mount_card(True)
        serial = int.from_bytes((self.devices / "mmcblk1p1").read_bytes()[0x64:0x68], "little")
        self.update()
        self.assertIn(("exfat:%08x" % serial, str(self.card)), self.header()[1])
        (self.devices / "mmcblk1p1").unlink()                # unreadable: an unknown volume, never kept away
        self.update()
        self.assertIn(("unknown:" + str(self.card), str(self.card)), self.header()[1])
        self.mount_card(False)
        self.update()
        self.assertFalse([k for k in self.rows(by_volume=True) if k[0].startswith("unknown:")])

    def test_usage(self):
        done = subprocess.run([sys.executable, "-B", str(INDEX)], env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 64)


    # ---- album art, album artist, playlists, date added (format 3)
    def playlists(self):
        lines = self.library.read_bytes().split(b"\n")
        return [os.fsdecode(unescape(l[10:])) for l in lines if l.startswith(b"#playlist\t")]

    def test_embedded_pictures_and_album_artist(self):
        store = Path(self.tmp.name)
        jpeg, png = support.cover(store, "c.jpg"), support.cover(store, "c.png", 64, "blue")
        huge = support.cover(store, "huge.jpg", 4100, "green", ("-q:v", "31"))
        album = self.phone / "Music" / "Comp"; album.mkdir(parents=True)
        tags = {"title": "Pictured", "artist": "Guest", "album": "Mix", "album_artist": "Various"}
        made = {
            "mp3": support.with_picture(self.files["mp3"], album / "a.mp3", jpeg, tags, {"title": "Album cover", "comment": "Cover (front)"}),
            "m4a": support.with_picture(self.files["aac"], album / "b.m4a", png, tags),
            "ogg": support.with_picture(self.files["vorbis"], album / "c.ogg", jpeg, dict(tags, ALBUMARTIST="Various")),
            "huge": support.with_picture(self.files["mp3"], album / "d.mp3", huge, tags),
            "damaged": support.id3_apic(self.files["mp3"], album / "e.mp3", jpeg.read_bytes()[:30] + os.urandom(3000)),
            "plain": self.put("vorbis", album),
            "untitled": support.with_picture(self.files["untagged"], album / "f.ogg", jpeg),
            # no tag anywhere but the picture's own description: the audio stream has no metadata of its own
            "picture title": support.id3_apic(support.bare_mp3(store, "bare.mp3"), album / "g.mp3", jpeg.read_bytes(), description=b"Album cover"),
        }
        self.update(); rows = self.rows()
        for name in ("mp3", "m4a", "ogg"):
            row = rows[str(made[name])]
            self.assertEqual((row["state"], row["picture"], row["album_artist"]), ("ok", "=", "Various"), name)
        self.assertEqual(rows[str(made["mp3"])]["title"], "Pictured")       # the picture's own title is not the song's
        self.assertEqual(rows[str(made["huge"])]["picture"], "")             # larger than 4096: not offered
        self.assertEqual(rows[str(made["huge"])]["state"], "ok")
        self.assertIn(rows[str(made["damaged"])]["picture"], ("", "="))      # whatever the probe saw: never a failure
        self.assertEqual(rows[str(made["damaged"])]["state"], "ok")
        self.assertEqual((rows[str(made["plain"])]["picture"], rows[str(made["plain"])]["album_artist"]), ("", ""))
        self.assertEqual(rows[str(made["picture title"])]["title"], "")      # a picture's title never names the song
        self.assertEqual((rows[str(made["picture title"])]["picture"], rows[str(made["untitled"])]["picture"]), ("=", "="))

    def test_folder_pictures_as_stock_chooses_them(self):
        store = Path(self.tmp.name); jpeg = support.cover(store, "c.jpg"); png = support.cover(store, "c.png", 64)
        def folder(path, *images):
            path.mkdir(parents=True, exist_ok=True); song = self.put("vorbis", path)
            for image in images:
                shutil.copy(png if image.endswith(".png") else jpeg, path / image)
            return song
        songs = {
            "best": folder(self.phone / "Music" / "A", "zz.jpg", "AlbumArtSmall.jpg", "my_albumart.jpg", "AlbumArt.jpg", "cover.png"),
            "prefix": folder(self.phone / "Music" / "B", "front.jpg", "albumart_large.jpg"),
            "contains": folder(self.phone / "Music" / "C", "cover.jpg", "x_albumart.jpg"),
            "jpg": folder(self.phone / "Music" / "D", "folder.jpg", "cover.jpg"),
            "png": folder(self.phone / "Music" / "E", "cover.png"),
            "download": folder(self.phone / "Download", "cover.jpg"),
            "downloads": folder(self.phone / "Music" / "Downloads", "cover.jpg"),
            "top": folder(self.phone, "cover.jpg"),
            "none": folder(self.phone / "Music" / "F"),
            "jpg over png": folder(self.phone / "Music" / "G", "a_front.png", "z.jpg"),
        }
        (self.phone / "Music" / "F" / ".hidden.jpg").write_bytes(jpeg.read_bytes())
        (self.phone / "Music" / "F" / "empty.jpg").write_bytes(b"")
        self.update(); rows = self.rows()
        picture = lambda name: rows[str(songs[name])]["picture"]
        self.assertEqual(picture("best"), str(self.phone / "Music/A/AlbumArt.jpg"))
        self.assertEqual(picture("prefix"), str(self.phone / "Music/B/albumart_large.jpg"))
        self.assertEqual(picture("contains"), str(self.phone / "Music/C/x_albumart.jpg"))
        self.assertEqual(picture("jpg"), str(self.phone / "Music/D/cover.jpg"))          # the first by name of equal ones
        self.assertEqual(picture("png"), str(self.phone / "Music/E/cover.png"))
        self.assertEqual(picture("jpg over png"), str(self.phone / "Music/G/z.jpg"))   # any .jpg (1) before a .png (0)
        for name in ("download", "downloads", "top", "none"):
            self.assertEqual(picture(name), "", name)
        # a picture file added later is seen without reading the song again; one removed goes too
        shutil.copy(jpeg, self.phone / "Music" / "F" / "albumart.jpg")
        result = self.update()
        self.assertEqual((result["read"], result["published"]), (0, 1))
        self.assertEqual(self.rows()[str(songs["none"])]["picture"], str(self.phone / "Music/F/albumart.jpg"))
        (self.phone / "Music" / "F" / "albumart.jpg").unlink()
        self.update(); self.assertEqual(self.rows()[str(songs["none"])]["picture"], "")

    def test_playlist_files_are_listed(self):
        music = self.phone / "Music"; music.mkdir()
        (music / "Road.m3u").write_text("a.mp3\n"); (music / "Mix.M3U8").write_text("")
        (music / ".hidden.m3u").write_text(""); (music / "notes.txt").write_text("")
        (music / "big.m3u").write_bytes(b"#" * (1024 * 1024 + 1))
        quiet = music / "Quiet"; quiet.mkdir(); (quiet / ".nomedia").write_text(""); (quiet / "q.m3u").write_text("")
        (self.card / "Lists").mkdir(); (self.card / "Lists" / "card.m3u").write_text("")
        self.update()
        self.assertEqual(sorted(self.playlists()), sorted([str(music / "Mix.M3U8"), str(music / "Road.m3u"), str(self.card / "Lists/card.m3u")]))
        self.mount_card(False)                                               # a card taken out: its playlists go
        self.update(); self.assertEqual(sorted(self.playlists()), sorted([str(music / "Mix.M3U8"), str(music / "Road.m3u")]))
        (music / "Road.m3u").unlink(); self.assertEqual(self.update()["published"], 1)
        self.assertEqual(self.playlists(), [str(music / "Mix.M3U8")])

    def test_added_is_kept_through_a_rename(self):
        music = self.phone / "Music"
        before = int(time.time()); first = self.put("mp3", music); self.update(); after = int(time.time())
        added = int(self.rows()[str(first)]["added"])
        self.assertTrue(before <= added <= after, (before, added, after))
        time.sleep(1.1)
        moved = music / "Sub" / "moved.mp3"; moved.parent.mkdir(); first.rename(moved)
        self.update(); self.assertEqual(int(self.rows()[str(moved)]["added"]), added)   # the same file: same date
        second = self.put("aac", music); self.update()
        self.assertGreater(int(self.rows()[str(second)]["added"]), added)

    def test_cost_of_a_first_index_and_of_an_unchanged_one(self):
        count = int(os.environ.get("MUSIC_INDEX_FILES", "120"))
        for i in range(count):
            name = ("mp3", "aac", "vorbis", "opus")[i % 4]
            folder = self.card / ("Artist %d" % (i % 7)) / ("Album %d" % (i % 13))
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.files[name], folder / ("%03d%s" % (i, self.files[name].suffix)))
        started = time.monotonic(); first = self.update(); first_s = time.monotonic() - started
        started = time.monotonic(); second = self.update(); second_s = time.monotonic() - started
        self.assertEqual((first["songs"], first["read"]), (count, count))
        self.assertEqual((second["read"], second["published"]), (0, 0))
        print("\n  index cost (host, decoder under qemu): %d files first %.2f s (%.1f ms/file), unchanged %.3f s, library %d bytes"
              % (count, first_s, first_s * 1000 / count, second_s, self.library.stat().st_size), file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
