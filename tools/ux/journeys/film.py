#!/usr/bin/env python3
"""Film the interface while keys are pressed, so that what happens BETWEEN two screens can be looked at:
transitions, scrolling under a held key, a toast arriving and leaving, a list being rebuilt, flicker.
Host only: the built ARM interface under qemu-arm in the journeys sandbox, synthetic fixtures, mocked commands.

    python3 -I -B tools/ux/journeys/film.py --binary build/gui/flip-ui --name settings-hold \\
            --keys "28,7,28:800,108=1:2500,108=0:600" [--theme dark] [--out DIR] [--fps 25] \\
            [--window START:END ...] [--event MS:LINE ...] [--gallery demo|page-0|empty] [--rows N] \\
            [--mock-delay MS] [--mock [MS:]NAME=TEXT ...]

Both displays (main 240x320, outer 128x128) are sampled about every 20 ms for the whole run. Output in DIR
(default build/logs/film):
  NAME.mp4             the run at real speed, main and outer display side by side (if ffmpeg is installed)
  NAME-strip.png       every frame at which either picture CHANGED, in order, labelled with its time, how long
                       the picture before it stayed, how much of the main display changed and the last key
  NAME-S-E.png         one per --window: START:END in film seconds, or kN[+OFFSET]:SECONDS after key-script
                       item N. The picture on screen at START and every change up to END, at full size, with
                       the outer display beside each frame when it changed after the first key
  NAME.txt             the start-up delay, the time each key was pressed, one line per change
Times are film times: seconds since the interface process was started. The interface begins its key script
about 1 s after its own start. Each key's time is read from the interface's state dump, which writes one record
just before each key: the record file's modification time, or the sample's time for all but the last of several
records that arrive between two samples. Writing a record costs the interface a few ms per key.

Fixtures (tools/ui-preview-fixtures.py, synthetic only) run in place in a private directory bound into the
sandbox at its own path, so the absolute picture paths in the mocks resolve: Gallery thumbnails, the photo
viewer, Gallery Delete and Details, and the conversation photo are real pictures.
  --gallery    which Gallery list the mock returns: demo (12 photos, the default), page-0 (48 of 60), empty
  --rows N     N extra synthetic threads, calls and contacts (numbers +1 555 010 01xx only), for long lists
  --mock-delay every mocked command answers MS later (the interface's FLIPUI_MOCK_DELAY_MS, 1..5000): it
               applies to ALL mocked commands; the interface has no per-command delay
  --mock       replace one file of the fixture's mock directory (e.g. flip-message.send, missing = empty) with
               TEXT (\\n and \\t are understood), at MS after start when given. A mocked command always exits 0,
               so "failing" means an output the screen treats as failure, e.g. an empty flip-message.send
Limits: this is the emulator's timing, not the phone's panel or its real frame rate; a change shorter than the
sampling step can be missed; a frame read while it is being drawn can be torn (listed as a tiny change)."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from PIL import Image, ImageChops, ImageDraw

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness

WIDTH, HEIGHT, LINE = 240, 320, 1024                  # main display: XRGB8888 in a 256-pixel-wide buffer
OUTER, OUTER_LINE = 128, 256                          # outer display: RGB565, 128x128
MAIN_BYTES, OUTER_BYTES = LINE * HEIGHT, OUTER_LINE * OUTER
GALLERIES = {"demo": "flip-media.gallery-demo", "page-0": "flip-media.gallery-page-0", "empty": None}
NAMES = {code: name for name, code in harness.KEYS.items()}
NAMES[harness.LID] = "lid"
BACKGROUND = (50, 50, 50)


def main_picture(raw):
    return Image.frombytes("RGBX", (LINE // 4, HEIGHT), raw[:MAIN_BYTES]).crop((0, 0, WIDTH, HEIGHT)).convert("RGB")


def outer_picture(raw):
    if len(raw) < OUTER_BYTES:
        return Image.new("RGB", (OUTER, OUTER), (0, 0, 0))
    return Image.frombytes("RGB", (OUTER, OUTER), raw[:OUTER_BYTES], "raw", "BGR;16", OUTER_LINE)


from keyscript import key_items


def key_label(code, value):
    if code == 0:
        return ""
    name = NAMES.get(code, str(code))
    if code == harness.LID:
        return {1: "lid closed", 0: "lid opened"}.get(value, "lid")
    return name + {1: " held", 0: " released"}.get(value, "")


def synthetic_rows(root, count):
    """count extra threads, calls and contacts, plainly synthetic, numbers +1 555 010 0120.. (fictional range)."""
    if not 0 <= count <= 80:
        raise ValueError("--rows must be 0..80")
    mock, threads, calls = root / "mock", [], []
    contacts = (root / "contacts").read_text().splitlines()
    ids = [int(line.split("\t")[0][2:]) for line in contacts if line.startswith("C ")]
    for n in range(count):
        number, serial = "+155501001%02d" % (20 + n), max(ids, default=0) + 1 + n
        contacts.append("C %d\t0\tSynthetic %02d\t\t\tm:%s" % (serial, n + 1, number))
        threads.append("%064x\t%s\tRead\tNov %d\t%s\tSynthetic message %02d\n" % (0xb000 + n, ("incoming", "outgoing")[n % 2], 15 - n % 14, number, n + 1))
        calls.append("%032x\t%s\t%s\tNov %d\t%s\t\n" % (0xc000 + n, ("incoming", "outgoing")[n % 2], ("Answered", "Missed")[n % 3 == 0], 15 - n % 14, number))
    if count:
        contacts = [("N %d" % (max(ids, default=0) + count + 1)) if line.startswith("N ") else line for line in contacts]
        (root / "contacts").write_text("\n".join(contacts) + "\n")
        with open(mock / "flip-message.threads-ui", "a") as stream:
            stream.writelines(threads)
        with open(mock / "flip-call-log.list-ui", "a") as stream:
            stream.writelines(calls)


def prepare(root, gallery, rows):
    """Fixture choices that hold for the whole run."""
    source = GALLERIES[gallery]
    (root / "mock/flip-media.list.gallery").write_text((root / "mock" / source).read_text() if source else "")
    for template in (root / "thumb-template").iterdir():      # what ui-previews-all.sh calls gallery_fixture
        shutil.copytree(template, root / "cache" / template.name, dirs_exist_ok=True)
    synthetic_rows(root, rows)


def mock_change(text):
    found = re.fullmatch(r"(?:(\d+):)?([A-Za-z0-9_-][A-Za-z0-9_.-]*)=(.*)", text, re.S)
    if not found:
        raise argparse.ArgumentTypeError("expected [MS:]NAME=TEXT, got %r" % text)
    return int(found.group(1) or 0) / 1000, found.group(2), found.group(3).replace("\\n", "\n").replace("\\t", "\t")


def event(text):
    moment, _, line = text.partition(":")
    if not moment.isdigit() or not line:
        raise argparse.ArgumentTypeError("expected MS:LINE, got %r" % text)
    return int(moment) / 1000, line


def window(text):
    """START:END in film seconds, or kN[+OFFSET]:SECONDS, starting OFFSET seconds after key-script item N
    (1-based) was pressed. Film times move by tens of ms from run to run; a window anchored to a key does not."""
    plain = re.fullmatch(r"([0-9.]+):([0-9.]+)", text)
    keyed = re.fullmatch(r"k(\d+)(?:\+([0-9.]+))?:([0-9.]+)", text)
    try:
        if plain:
            anchor, first, second = None, float(plain.group(1)), float(plain.group(2))
        else:
            anchor, first, second = int(keyed.group(1)), float(keyed.group(2) or 0), float(keyed.group(3))
    except (AttributeError, ValueError):
        raise argparse.ArgumentTypeError("expected START:END or kN[+OFFSET]:SECONDS, got %r" % text)
    if anchor is None and second <= first or anchor is not None and (anchor < 1 or second <= 0):
        raise argparse.ArgumentTypeError("window %r is empty" % text)
    return text, anchor, first, second


def resolve(span, pressed):
    """(start, end) in film seconds for a parsed --window, or None when its key was never pressed."""
    _, anchor, first, second = span
    if anchor is None:
        return first, second
    if anchor > len(pressed):
        return None
    return pressed[anchor - 1] + first, pressed[anchor - 1] + first + second


def record(binary, keys, theme, events=(), mocks=(), gallery="demo", rows=0, mock_delay=0, step=0.02):
    """Returns (status, frames, key times, seconds). frames: [(film seconds, main raw, outer raw)] for every sample
    at which either display differed from the sample before; key times: film seconds of each key-script item."""
    bench = harness.Bench(binary)
    root = bench.fixtures.resolve()                       # the mocks name pictures by this path: bound at itself
    prepare(root, gallery, rows)
    seconds = math.ceil(1 + harness.duration_ms(keys) / 1000 + 2.5)
    dump = root / "keys.jsonl"
    values = {"FLIPUI_FAKEFB": root / "fb0", "FLIPUI_FAKEFB1": root / "fb1", "FLIPUI_MOCK": root / "mock", "FLIP_CONTACTS": root / "contacts",
              "FLIP_FILE_ROOT": root / "files", "FLIP_FILE_MOUNTS": root / "mounts", "FLIPUI_EVENTS": root / "events",
              "FLIP_T9_DICT": bench.dictionary / "t9-en.tsv", "FLIPUI_KEYSCRIPT": keys, "FLIPUI_EXIT_AFTER": seconds,
              "FLIPUI_STATE_DUMP": dump, "FLIP_CAMERA_PHOTO_DIR": root / "gallery", "FLIP_MEDIA_CACHE": root / "cache",
              "FLIPUI_GALLERY_TOKEN": "9" * 32, "FLIPUI_CAMERA_FRAME": root / "camera.bgra"}
    if theme == "dark":
        values["FLIPUI_THEME"] = "dark"
    if mock_delay:
        values["FLIPUI_MOCK_DELAY_MS"] = mock_delay
    for moment, name, text in mocks:
        if not moment:                                    # mocks that hold from the start
            (root / "mock" / name).write_text(text)
    pending = sorted([(moment, "event", line) for moment, line in events] + [item for item in mocks if item[0]])
    command = harness.SANDBOX + ["--dir", "/etc/flip", "--bind", str(root), str(root), "--ro-bind", str(bench.dictionary), str(bench.dictionary)]
    for name, value in values.items():
        command += ["--setenv", name, str(value)]
    frames, pressed, last, seen = [], [], None, 0
    with harness.host_slot():
        process = subprocess.Popen(command + ["qemu-arm", str(root / "flip-ui")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        started, wall = time.monotonic(), time.time()
        while process.poll() is None and time.monotonic() - started < seconds + 20:
            now = time.monotonic() - started
            while pending and now >= pending[0][0]:
                moment, kind, text = pending.pop(0)
                if kind == "event":                       # e.g. an incoming call, as the radio would report it
                    with open(root / "events", "a") as stream:
                        stream.write("%d %s\n" % (time.time(), text))
                else:
                    (root / "mock" / kind).write_text(text)
            main, outer = read(root / "fb0"), read(root / "fb1")
            try:
                record_state = dump.stat()
                size, written = record_state.st_size, record_state.st_mtime - wall
            except OSError:
                size, written = 0, now
            if size > seen:                               # one record per key, written just before the key
                with open(dump, "rb") as stream:
                    stream.seek(seen)
                    chunk = stream.read(size - seen)
                lines = chunk.count(b"\n")
                seen += chunk.rfind(b"\n") + 1 if lines else 0
                # The last new record was written at the file's modification time, which is exact even when this
                # loop was late (a busy machine); earlier records in the same chunk only have this sample's time.
                if lines:
                    pressed += [now] * (lines - 1) + [min(now, max(written, pressed[-1] if pressed else 0.0))]
            if len(main) >= MAIN_BYTES:
                digest = hashlib.md5(main[:MAIN_BYTES] + outer[:OUTER_BYTES]).digest()
                if digest != last:
                    frames.append((now, main[:MAIN_BYTES], outer[:OUTER_BYTES])); last = digest
            time.sleep(step)
        if process.poll() is None:
            process.kill()
        status = process.wait()
    reasons = []
    try:
        reasons = [json.loads(line).get("reason") for line in dump.read_text().splitlines()]
    except (OSError, ValueError):
        pass
    keys_pressed = [moment for moment, reason in zip(pressed, reasons) if reason == "before-key"]
    return status, frames, keys_pressed, seconds


def read(path):
    try:
        return path.read_bytes()
    except OSError:
        return b""


def changed_share(one, two):
    """Fraction of the pixels that differ between two pictures of the same size."""
    if one.size != two.size:
        return 1.0
    mask = ImageChops.difference(one, two).convert("L").point(lambda value: 255 if value else 0)
    return mask.histogram()[255] / (one.width * one.height)


def compose(main, outer, scale, with_outer):
    """The main display with the outer display beside it, top-aligned, at scale (1 or 1/2)."""
    wide, high, side = int(WIDTH * scale), int(HEIGHT * scale), int(OUTER * scale)
    if scale != 1:
        main, outer = main.resize((wide, high), Image.LANCZOS), outer.resize((side, side), Image.LANCZOS)
    canvas = Image.new("RGB", (wide + (side + 4 if with_outer else 0), high), BACKGROUND)
    canvas.paste(main, (0, 0))
    if with_outer:
        canvas.paste(outer, (wide + 4, 0))
    return canvas


def sheet(cells, columns, scale, with_outer, path):
    """A contact sheet: each cell is (picture pair, label)."""
    sample = compose(*cells[0][0], scale, with_outer) if cells else Image.new("RGB", (int(WIDTH * scale), int(HEIGHT * scale)))
    wide, high = sample.width, sample.height
    rows = max(1, math.ceil(len(cells) / columns))
    strip = Image.new("RGB", (min(columns, max(1, len(cells))) * (wide + 4), rows * (high + 22)), BACKGROUND)
    draw = ImageDraw.Draw(strip)
    for index, (pair, label) in enumerate(cells):
        x, y = (index % columns) * (wide + 4) + 2, (index // columns) * (high + 22) + 2
        strip.paste(compose(*pair, scale, with_outer), (x, y))
        draw.text((x, y + high + 1), label, fill=(255, 255, 140))
    strip.save(path, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--binary", required=True); parser.add_argument("--name", required=True); parser.add_argument("--keys", required=True)
    parser.add_argument("--theme", choices=("light", "dark"), default="light")
    parser.add_argument("--event", action="append", default=[], type=event, help='MS:LINE appended to the radio event file MS after start, e.g. 2000:+FLIPCALL: 4,1,1,"+15550100100"')
    parser.add_argument("--window", action="append", default=[], type=window, help="START:END film seconds, or kN[+OFFSET]:SECONDS after key-script item N: full-size close-up (repeatable)")
    parser.add_argument("--gallery", choices=sorted(GALLERIES), default="demo")
    parser.add_argument("--rows", type=int, default=0, help="extra synthetic threads, calls and contacts (0..80)")
    parser.add_argument("--mock-delay", type=int, default=0, help="every mocked command answers this many ms later (1..5000)")
    parser.add_argument("--mock", action="append", default=[], type=mock_change, help="[MS:]NAME=TEXT: mock file NAME holds TEXT (from MS after start)")
    parser.add_argument("--out", default=str(harness.ROOT / "build/logs/film")); parser.add_argument("--fps", type=int, default=25)
    options = parser.parse_args()
    try:
        items = key_items(options.keys)
    except ValueError as error:
        parser.error(str(error))
    if not 0 <= options.rows <= 80:
        parser.error("--rows must be 0..80")
    if not 0 <= options.mock_delay <= 5000:
        parser.error("--mock-delay must be 0..5000 (the interface ignores longer delays)")
    if not shutil.which("qemu-arm") or not shutil.which("bwrap") or not Path(options.binary).is_file():
        print("qemu-arm, bwrap and a built interface are needed", file=sys.stderr)
        return 2
    out = Path(options.out); out.mkdir(parents=True, exist_ok=True)
    status, frames, pressed, seconds = record(options.binary, options.keys, options.theme, options.event, options.mock,
                                              options.gallery, options.rows, options.mock_delay)
    if not frames:
        print("no frame was produced (status %s)" % status, file=sys.stderr)
        return 2
    labels = [(moment, key_label(code, value)) for moment, (code, value, _) in zip(pressed, items)]
    pictures = [(main_picture(main), outer_picture(outer)) for _, main, outer in frames]
    outer_changes = len({hashlib.md5(outer).digest() for _, _, outer in frames})
    begin_keys = pressed[0] if pressed else 0.0
    outer_moves = any(frames[i][2] != frames[i - 1][2] for i in range(1, len(frames)) if frames[i][0] >= begin_keys)
    lines, cells = [], []
    for index, (moment, _, _) in enumerate(frames):
        held = moment - frames[index - 1][0] if index else 0.0
        share = changed_share(pictures[index - 1][0], pictures[index][0]) if index else 1.0
        outer_share = changed_share(pictures[index - 1][1], pictures[index][1]) if index else 1.0
        after = next((label for when, label in reversed(labels) if when <= moment and label), "")
        lines.append("%7.3f s  previous picture held %6.0f ms  main changed %5.1f%%  outer changed %5.1f%%  after %s" % (
            moment, held * 1000, share * 100, outer_share * 100, after or "-"))
        cells.append((moment, pictures[index], "%.2fs +%dms %d%% %s" % (moment, held * 1000, share * 100, after)))
    start = pressed[0] if pressed else None
    delay = ("keys began at %.3f s of film time (when the first key-script record was written)" % start if start is not None
             else "keys began: not observed (no state-dump record; was the binary built without the state dump?)")
    key_lines = ["%7.3f s  %s" % (moment, key_label(code, value) or "wait") for moment, (code, value, _) in zip(pressed, items)]
    if len(pressed) < len(items):
        key_lines.append("%d of %d key-script items were not observed before the run ended" % (len(items) - len(pressed), len(items)))
    header = ["keys: %s" % options.keys, "theme: %s  gallery: %s  extra rows: %d  mock delay: %d ms" % (options.theme, options.gallery, options.rows, options.mock_delay),
              "events: %s" % ("; ".join("%.3f s %s" % item for item in options.event) or "none"),
              "mocks: %s" % ("; ".join("%.3f s %s" % item[:2] for item in options.mock) or "none"),
              "exit status: %s" % status, delay, "outer display: sampled, %d distinct pictures" % outer_changes,
              "%d changes in %d s" % (len(frames), seconds), "", "key times (film time):"] + key_lines + ["", "changes:"]
    (out / (options.name + ".txt")).write_text("\n".join(header + lines) + "\n")
    sheet([(pair, label) for _, pair, label in cells], 8, 0.5, True, out / (options.name + "-strip.png"))
    written = [options.name + "-strip.png"]
    for span in options.window:
        times = resolve(span, pressed)
        if times is None:
            print("window %s: key %d was never pressed" % (span[0], span[1]), file=sys.stderr)
            continue
        begin, end = times
        name = "%s-%.2f-%.2f.png" % (options.name, begin, end)
        # The picture already on screen when the window opens comes first: a window is never empty.
        first = max([index for index, cell in enumerate(cells) if cell[0] <= begin], default=0)
        shown = [(pair, label) for moment, pair, label in cells[first:] if moment <= end]
        sheet(shown, 4, 1, outer_moves, out / name)          # the outer display only when it changed after the first key
        written.append("%s (%d frames)" % (name, len(shown)))
    if shutil.which("ffmpeg"):
        size = compose(*pictures[0], 1, True).size
        video = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % size, "-r", str(options.fps),
                                  "-i", "-", "-vf", "scale=%d:%d:flags=neighbor" % (size[0] * 2, size[1] * 2), "-pix_fmt", "yuv420p",
                                  str(out / (options.name + ".mp4"))], stdin=subprocess.PIPE)
        index, composed = 0, None
        for n in range(int((frames[-1][0] + 1.0) * options.fps)):
            moved = False
            while index + 1 < len(frames) and frames[index + 1][0] <= n / options.fps:
                index += 1; moved = True
            if composed is None or moved:
                composed = compose(*pictures[index], 1, True).tobytes()
            video.stdin.write(composed)
        video.stdin.close(); video.wait()
        written.append(options.name + ".mp4")
    print("%s: %d picture changes in %d s; %s; files in %s: %s" % (options.name, len(frames), seconds, delay, out, ", ".join(written)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
