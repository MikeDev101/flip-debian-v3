#!/usr/bin/python3 -B
"""Synthetic Music fixtures for the interface previews and journeys (no real names, no audio content):
writes MOCK/music-library.tsv (the published index, as flip-music-index writes it), MOCK/flip-music-index.update
(the index job's answer) and empty song files under FILES/Music so Details, Share and Delete find a file. Also,
synthetic pictures (flat shapes drawn here) for three albums as the thumbnail worker would make them (MOCK/../cache,
MOCK/flip-media.thumbnails), two playlist files in FILES/Music, and plays (MOCK/music-plays) for Most played.

    fixtures.py MOCK FILES [--empty | --rows N | --empty-no-index | --waiting N | --card DIR VOLUME | --quiet-folder]
--empty-no-index: no published library at all and an index job that answers nothing (first start, or unavailable).
--waiting N: the index job says N files wait for the decoder. --card DIR VOLUME: two songs on a card mounted at DIR
whose volume identity is VOLUME. --quiet-folder: Music/Quiet holds .nomedia (watched, not read).
--real-audio: each song is a real synthetic tone (30 s, Ogg Vorbis, made by the host's ffmpeg), for runs against the
audio daemon and flip-music instead of the simulated playback."""
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

ARTISTS = ["Aster Lane", "Blue Harbor", "Cedar Echo"]
ALBUMS = {"Aster Lane": ["Morning Static", "Paper Lanterns"], "Blue Harbor": ["Low Tide"], "Cedar Echo": ["Field Notes"]}
TITLES = ["Open Window", "Night Bus", "Slow Signal", "Glass Rain", "Northbound", "Quiet Engines", "Harbor Lights",
          "Small Hours", "Kite Season", "Long Weekend", "Copper Sky", "First Light"]


def escape(value):
    return str(value).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def main():
    mock, files = Path(sys.argv[1]), Path(sys.argv[2])
    if "--empty-no-index" in sys.argv:
        (mock / "music-library.tsv").unlink(missing_ok=True)
        (mock / "flip-music-index.update").write_text("")
        return
    empty = "--empty" in sys.argv
    extra = int(sys.argv[sys.argv.index("--rows") + 1]) if "--rows" in sys.argv else 0
    rows, n = [], 0
    card = sys.argv[sys.argv.index("--card") + 1:sys.argv.index("--card") + 3] if "--card" in sys.argv else None
    waiting = int(sys.argv[sys.argv.index("--waiting") + 1]) if "--waiting" in sys.argv else 0
    pictures, playlists = {}, []
    now = int(time.time())
    if not empty:
        for artist in ARTISTS:
            for album in ALBUMS[artist]:
                for track in range(1, 4):
                    title = TITLES[n % len(TITLES)]; n += 1
                    singer = "Night Choir" if title == "Northbound" else artist      # a guest: the album stays Aster Lane's
                    folder = files / "Music" / artist / album
                    folder.mkdir(parents=True, exist_ok=True)
                    path = folder / ("%02d %s.mp3" % (track, title))
                    if "--real-audio" in sys.argv:
                        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=%d:duration=30" % (300 + 40 * n),
                                        "-c:a", "libvorbis", "-q:a", "1", "-f", "ogg", str(path)], check=True)
                    else:
                        path.write_bytes(b"synthetic %d" % n)          # a distinct size per song
                    rows.append((str(path), title, singer, album, track, 150000 + 13000 * n))
                    if album in ("Field Notes", "Paper Lanterns"):
                        pictures[str(path)] = "="                           # a picture inside the song
                    elif album == "Morning Static":
                        pictures[str(path)] = str(folder / "cover.jpg")     # the folder's picture file
        for i in range(8 if "--many-albums" in sys.argv else 0):     # albums below the first screen, with pictures
            folder = files / "Music" / "Shelf" / ("Shelf %d" % i); folder.mkdir(parents=True, exist_ok=True)
            path = folder / "01 Track.mp3"; path.write_bytes(b"shelf %d" % i)
            rows.append((str(path), "Shelf track %d" % i, "Shelf Artist", "Shelf %d" % i, 1, 90000)); pictures[str(path)] = "="
        for i in range(extra):
            folder = files / "Music" / "Long list"; folder.mkdir(parents=True, exist_ok=True)
            path = folder / ("Tone %03d.ogg" % i); path.write_bytes(b"")
            rows.append((str(path), "Tone %03d" % i, "Test Signal", "Long list", i + 1, 61000))
        untagged = files / "Music" / "Untagged"; untagged.mkdir(parents=True, exist_ok=True)
        (untagged / "voice memo 2.wav").write_bytes(b"")
        rows.append((str(untagged / "voice memo 2.wav"), "", "", "", 0, 42000))
    volumes = {p: "phone" for p, *_ in rows}
    if card:
        folder = Path(card[0]) / "Albums"; folder.mkdir(parents=True, exist_ok=True)
        for i, title in enumerate(("Card Song A", "Card Song B")):
            path = folder / ("%02d %s.ogg" % (i + 1, title)); path.write_bytes(b"card %d" % i)
            rows.append((str(path), title, "Card Artist", "Card Album", i + 1, 200000)); volumes[str(path)] = card[1]
    quiet = []
    if "--quiet-folder" in sys.argv:
        folder = files / "Music" / "Quiet"; folder.mkdir(parents=True, exist_ok=True)
        (folder / ".nomedia").write_text(""); quiet.append(str(folder))
    if rows and "--no-playlists" not in sys.argv:
        music = files / "Music"
        (music / "Road trip.m3u").write_text("#EXTM3U\nLost/gone.mp3\nCedar Echo/Field Notes/03 First Light.mp3\n#EXTINF:150,Glass Rain\n"
                                             "Aster Lane/Paper Lanterns/01 Glass Rain.mp3\nBlue Harbor/Low Tide/02 Small Hours.mp3\n")
        (music / "Evening.m3u").write_text("#EXTM3U\n")
        playlists = [str(music / "Evening.m3u"), str(music / "Road trip.m3u")]
        if "--lost-playlist" in sys.argv:
            (music / "Evening.m3u").unlink()                                # listed by the last index, gone since
        plays = {"03 First Light.mp3": (6, 3600), "02 Copper Sky.mp3": (3, 60), "02 Night Bus.mp3": (1, 7200)}
        (mock / "music-plays").write_text("#flip-music-plays 1\n" + "".join(
            "%d\t%d\tphone\t%s\n" % (count, now - ago, escape(p)) for p, *_ in rows for name, (count, ago) in plays.items() if p.endswith("/" + name)))
    else:
        (mock / "music-plays").unlink(missing_ok=True)
    thumbnails(mock, pictures, "--no-pictures" in sys.argv)
    # Format 3, with the identity of each file as created here (the interface acts only on that file).
    lines = ["#flip-music 3", "#decoder\tfixture", "#volume\tphone\t%s" % files] + (["#volume\t%s\t%s" % (card[1], card[0])] if card else [])
    lines += ["#playlist\t" + escape(p) for p in playlists]
    for p, t, a, b, k, d in sorted(rows):
        info = os.lstat(p)
        album_artist = "Aster Lane" if b == "Paper Lanterns" else ""
        added = now - (2 if b in ("Field Notes", "Low Tide") else 30) * 86400    # Recently added: those two albums
        lines.append("\t".join(escape(v) for v in (p, t, a, b, album_artist, k, d, pictures.get(p, ""), added, volumes[p],
                                                   info.st_ino, info.st_size, info.st_mtime_ns, "ok")))
    (mock / "music-library.tsv").write_text("\n".join(lines) + "\n")
    # The index job's answer: the folders to watch, the decoder, then the summary (nothing changed).
    folders = sorted({os.path.dirname(p) for p, *_ in rows} | ({str(files / "Music")} if rows else set()))
    answer = ["D\t" + escape(f) for f in [str(files)] + folders + quiet] + ["F\t" + str(mock.parent / "bin" / "flip-ffmpeg")]
    (mock.parent / "bin").mkdir(exist_ok=True)
    (mock / "flip-music-index.update").write_text("\n".join(answer + ["OK\t%d\t0\t0\t%d" % (len(rows), waiting)]) + "\n")


def thumbnails(mock, pictures, broken=False):
    """The thumbnail worker's answers for the pictures: synthetic art (shapes on a colour) at the row and Now playing
    sizes in the shared cache (MOCK/../cache/TOKEN, FLIPUI_GALLERY_TOKEN), listed in MOCK/flip-media.thumbnails after
    what the preview fixtures put there. broken: every picture fails (the designed fallback)."""
    from PIL import Image, ImageDraw
    base = mock / "flip-media.thumbnails.base"
    if not base.exists():
        answer = mock / "flip-media.thumbnails"
        base.write_text(answer.read_text() if answer.exists() else "")
    token = os.environ.get("FLIPUI_GALLERY_TOKEN", "9" * 32)
    cache = mock.parent / "cache" / token; cache.mkdir(parents=True, exist_ok=True)
    styles = {"Field Notes": ("#2f6f5e", "#f2d27a"), "Paper Lanterns": ("#7a2f4f", "#f6a96b"), "Morning Static": ("#24476b", "#9fd3e6")}
    styles.update({"Shelf %d" % i: ("#2f6f5e", "#f2d27a") for i in range(8)})
    rows = []
    for source in sorted(set(pictures.values()) | {p for p, v in pictures.items() if v == "="}):
        song = source if source.endswith(".mp3") else None
        album = Path(song or source).parent.name if song else Path(source).parent.name
        if source != "=" and not broken and album in styles:
            back, front = styles[album]
            for side in (40, 64, 120):
                art = Image.new("RGB", (side, side), back); draw = ImageDraw.Draw(art)
                draw.ellipse((side * .18, side * .18, side * .82, side * .82), fill=front)
                draw.rectangle((side * .40, side * .05, side * .60, side * .95), fill=back)
                name = "thumb-%s.bgra" % hashlib.sha256(("%s\0%d" % (source, side)).encode()).hexdigest()[:32]
                (cache / name).write_bytes(art.convert("RGBA").tobytes("raw", "BGRA"))
                rows.append("%s\t%s\t0\t\t\t\n" % (source, cache / name))
        elif source != "=":
            rows.append("%s\t\t1\t\t\t\n" % source)
    if "--no-pictures" not in sys.argv:
        for path in [p for p in pictures.values() if p != "=" and not p.endswith(".mp3")]:
            Path(path).write_bytes(b"synthetic picture")
    (mock / "flip-media.thumbnails").write_text(base.read_text() + "".join(rows))


if __name__ == "__main__":
    main()
