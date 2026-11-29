#!/usr/bin/python3 -B
"""On-phone journeys: be the user on the connected handset, and check what the screen says.

    tools/acceptance/phone-journey/journey.py [--list] [--publish] NAME...

--publish also saves the screens a journey marks (phone.publish) into screenshots/, the tracked gallery of real
phone captures, with a section in its README; only for a journey that passes. A journey marks only screens that
show its own synthetic data: never a list with real numbers or names, a real photo or the Wi-Fi name.

A journey presses real keys (evdev, tools/key-send.py), reads the real framebuffer and checks the words a
person would read there (tesseract on the host), and checks the phone's own stores (a folder's file list).
It makes its own test data on the phone the way a user would (the camera, the keypad) and removes it again;
it never confirms a deletion unless the question on the screen is exactly the one expected.

Privacy: screens stay in a private temporary folder (0700), removed at the end; what was read from a screen is
never printed, only the expected words that were or were not seen; file names are never printed, only counts.
A failed journey keeps its last screen in that folder and says where.

Needs the phone connected over USB (tools/flip) and tesseract on the host.
"""
import base64
import contextlib
import importlib.util
import json
import re
import secrets
import shutil
import shlex
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

TOOLS = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
FLIP = TOOLS / "flip"

OK, LEFT_SOFT, RIGHT_SOFT, BACK, END = 28, 139, 48, 158, 116
UP, DOWN, LEFT, RIGHT, STAR, HASH = 103, 108, 105, 106, 522, 523


def digit(character):
    """The key code of a keypad digit."""
    return 11 if character == "0" else int(character) + 1


class JourneyError(Exception):
    pass


class SettingUnconfirmed(JourneyError):
    returncode = 3


class SettingOutcomeUnknown(JourneyError):
    def __init__(self, message, returncode=None):
        super().__init__(message)
        self.returncode = returncode


SETTING_REMOTE = 'import base64,json,os,pwd,re,stat,sys\nROOT,LIB=sys.argv[1:]\nsys.path.insert(0,LIB)\nos.environ["FLIP_ATOMIC_LIBRARY"]=os.path.join(LIB,"libflip-atomic.so")\nfrom flip_atomic import write_bytes,PublicationUnconfirmed\nfrom sqlite_durable import sync_directory\nLIMIT=1024*1024\ntry:\n request=json.load(sys.stdin);name=request[\'name\'];op=request[\'op\']\n if not isinstance(name,str) or not re.fullmatch(r\'[a-z][a-z0-9_-]{0,63}\',name):raise ValueError(\'invalid setting name\')\n if op not in (\'read\',\'write\',\'remove\') or set(request)-{\'op\',\'name\',\'held\'}:raise ValueError(\'invalid operation\')\n if os.path.realpath(ROOT)!=os.path.abspath(ROOT):raise ValueError(\'noncanonical setting directory\')\n directory=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)\n try:\n  if op==\'read\':\n   try:fd=os.open(name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory)\n   except FileNotFoundError:held=None\n   else:\n    try:\n     before=os.fstat(fd)\n     if not stat.S_ISREG(before.st_mode) or before.st_size>LIMIT:raise ValueError(\'setting is not a bounded regular file\')\n     data=b\'\'\n     while True:\n      try:chunk=os.read(fd,min(65536,LIMIT+1-len(data)))\n      except InterruptedError:continue\n      if not chunk:break\n      data+=chunk\n      if len(data)>LIMIT:raise ValueError(\'setting exceeds limit\')\n     after=os.fstat(fd);named=os.stat(name,dir_fd=directory,follow_symlinks=False)\n     identity=lambda x:(x.st_dev,x.st_ino,x.st_mode,x.st_uid,x.st_gid,x.st_size,x.st_mtime_ns,x.st_ctime_ns)\n     if identity(before)!=identity(after) or identity(after)!=identity(named):raise ValueError(\'setting changed during snapshot\')\n     held=[format(stat.S_IMODE(after.st_mode),\'o\'),base64.b64encode(data).decode(),f\'{after.st_uid}:{after.st_gid}\']\n    finally:os.close(fd)\n   result={\'status\':\'ok\',\'held\':held}\n  elif op==\'write\':\n   held=request[\'held\']\n   if not isinstance(held,list) or len(held)!=3 or not re.fullmatch(r\'[0-7]{1,4}\',held[0]):raise ValueError(\'invalid setting mode\')\n   data=base64.b64decode(held[1],validate=True)\n   if len(data)>LIMIT:raise ValueError(\'setting exceeds limit\')\n   owner=held[2]\n   if owner is None:\n    user=pwd.getpwnam(\'flip-ui\');owner=(user.pw_uid,user.pw_gid)\n   else:\n    if not isinstance(owner,str) or not re.fullmatch(r\'[0-9]+:[0-9]+\',owner):raise ValueError(\'invalid setting owner\')\n    owner=tuple(map(int,owner.split(\':\')))\n   if any(not 0<=number<0xffffffff for number in owner):raise ValueError(\'invalid setting owner\')\n   write_bytes(os.path.join(ROOT,name),data,int(held[0],8),owner=owner)\n   result={\'status\':\'ok\'}\n  else:\n   try:os.unlink(name,dir_fd=directory)\n   except FileNotFoundError:pass\n   try:sync_directory(ROOT)\n   except OSError as error:raise PublicationUnconfirmed(error.errno,\'setting removal not confirmed\') from error\n   result={\'status\':\'ok\'}\n finally:os.close(directory)\nexcept Exception as error:\n unconfirmed=isinstance(error,PublicationUnconfirmed)\n print(json.dumps({\'status\':\'unconfirmed\' if unconfirmed else \'failed\',\'error\':type(error).__name__}))\n raise SystemExit(3 if unconfirmed else 1)\nprint(json.dumps(result))\n'


def normal(text):
    """Text as compared: lower case, every dash a '-', only what a reader would match on, single spaces."""
    text = text.lower().replace("−", "-").replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.,?=+\- ]", " ", text)).strip()


def dark_bands(grey):
    """(top, bottom) of each run of rows whose background is dark, tall enough to hold a line of text."""
    width, height = grey.size
    pixels = grey.load()
    dark = [sorted(pixels[x, y] for x in range(0, width, 4))[width // 8] < 90 for y in range(height)]
    bands, start = [], None
    for y, is_dark in enumerate(dark + [False]):
        if is_dark and start is None:
            start = y
        elif not is_dark and start is not None:
            if 14 <= y - start <= 90:
                bands.append((max(0, start - 2), min(height, y + 2)))
            start = None
    return bands


VOICE = TOOLS / "telephony/far-end/voice.py"


def far_end(*arguments, timeout=240, must=True):
    """One command of the far end (tools/telephony/far-end). A refusal stops the journey with the command's name
    (never its output: that may name a number)."""
    done = subprocess.run([sys.executable, str(VOICE), *arguments], capture_output=True, text=True, timeout=timeout)
    if must and done.returncode:
        raise JourneyError(f"the far end refused: {arguments[0]}")
    return done


def far_end_ready():
    return VOICE.is_file() and not far_end("status", timeout=60, must=False).returncode


WORDS = ("amber", "birch", "cedar", "delta", "ember", "fable", "grape", "hazel", "ivory", "jade", "kite", "lemon",
         "maple", "north", "ocean", "pearl", "quilt", "river", "stone", "tulip", "umber", "vivid", "wheat", "zebra")


def words(count=2):
    """A test text nobody else sends and the screen reader reads right: COUNT plain words of at most five letters
    chosen at random, short enough to stay whole in a list row behind one more word. A string of random letters is
    not read right ("pcnrfkf" came back as "penrfkf", 2026-11-20)."""
    return " ".join(secrets.choice(WORDS) for _ in range(count))


def text_lines(grey, most=10, *, sample_step=2, min_marks=2):
    """(top, bottom) of the single lines of text on a screen: runs of rows where a few pixels differ from the row's
    own shade, as tall as a line of text. A short line ("1 call") is only read right when it is read alone and large."""
    if sample_step not in (1, 2) or type(min_marks) is not int or min_marks < 1:
        raise ValueError('Invalid text-line sampling')
    width, height = grey.size
    pixels = grey.load()
    def inked(y):
        row = [pixels[x, y] // 32 for x in range(0, width, sample_step)]
        shade = max(set(row), key=row.count)
        marks = sum(1 for v in row if abs(v - shade) >= 2)
        return min_marks <= marks <= len(row) * 7 // 10
    lines, start, last = [], None, None
    for y in range(height + 1):
        on = y < height and inked(y)
        if on and start is None:
            start = y
        if on:
            last = y
        elif start is not None and (y == height or y - last > 2):
            if 7 <= last - start + 1 <= 36:
                lines.append((start, last))
            start = None
    return lines[:most]


def read(image):
    """The words on a screen picture, normalised. No single pass reads every kind of text on these screens (small
    dark text, large coloured digits, light text on the dark bars and toasts), so several are made and joined: the
    picture as it is, and black-and-white at two thresholds for dark text and for light text."""
    grey = image.convert("L")
    passes = [grey.resize((grey.width * 3, grey.height * 3), Image.LANCZOS)]
    for threshold in (140, 200):
        for picture in (grey.point(lambda v, t=threshold: 0 if v < t else 255),
                        grey.point(lambda v, t=threshold: 0 if v > 255 - t else 255)):
            passes.append(picture.resize((grey.width * 2, grey.height * 2), Image.LANCZOS))
    # the foot of the screen on its own (a toast and the softkey bar: light text on dark, lost beside a bright page)
    foot = grey.crop((0, grey.height * 3 // 4, grey.width, grey.height))
    for picture in (foot, ImageOps.invert(foot), foot.point(lambda v: 0 if v > 150 else 255)):
        passes.append(picture.resize((foot.width * 3, foot.height * 3), Image.LANCZOS))
    # a short line alone on the page (a lone number) is only found as sparse text
    sparse = [passes[0], passes[1], passes[3]]
    # each dark band (the title, the focused row, a toast, the softkey bar) read alone as light text
    bands = [ImageOps.invert(grey.crop((0, top, grey.width, bottom))).resize((grey.width * 3, (bottom - top) * 3), Image.LANCZOS)
             for top, bottom in dark_bands(grey)]
    # each line of text alone, four times its size, as one line; light text on a dark row is turned dark on light
    alone = []
    for top, bottom in text_lines(grey):
        line = grey.crop((0, max(0, top - 6), grey.width, min(grey.height, bottom + 7)))
        if page_shade(line) < 110:
            line = ImageOps.invert(line)
        alone.append(line.resize((line.width * 4, line.height * 4), Image.LANCZOS))
    found = []
    with tempfile.TemporaryDirectory(prefix="journey-read-") as tmp:
        for index, (picture, mode) in enumerate([(p, "6") for p in passes] + [(p, "11") for p in sparse] +
                                                [(p, "6") for p in bands] + [(p, "11") for p in bands] +
                                                [(p, "7") for p in alone]):
            path = Path(tmp) / f"{index}.png"
            picture.save(path)
            result = subprocess.run(["tesseract", str(path), "-", "--psm", mode], capture_output=True, text=True)
            if result.returncode:
                raise JourneyError("tesseract failed")
            found.append(result.stdout)
    return "\n".join(normal(line) for text in found for line in text.splitlines() if normal(line))


def accent_bands(image):
    """(top, bottom) of each run of rows that are mostly the accent blue: the highlighted choice of a drop-down."""
    red, green, blue = image.convert("RGB").split()
    width, height = image.size
    r, g, b = red.load(), green.load(), blue.load()
    def accent(y):
        hits = sum(1 for x in range(0, width, 4) if b[x, y] > 140 and b[x, y] > r[x, y] + 80 and b[x, y] > g[x, y] + 40)
        return hits * 4 > width // 2
    bands, start = [], None
    for y in range(height + 1):
        on = y < height and accent(y)
        if on and start is None:
            start = y
        elif not on and start is not None:
            if 14 <= y - start <= 90:
                bands.append((start, y))
            start = None
    return bands


def dark_tile(grey):
    """(left, top, right, bottom) of a dark block narrower than the screen between title and softkeys: the focused
    tile of a grid. None when there is none."""
    width, height = grey.size
    pixels = grey.load()
    rows = [sum(1 for x in range(0, width, 2) if pixels[x, y] < 60) * 2 for y in range(height)]
    best, start = None, None
    for y in range(31, height - 29):
        inside = 16 <= rows[y] < width * 3 // 4       # a wide name leaves few dark pixels in its rows
        if inside and start is None:
            start = y
        elif not inside and start is not None:
            if y - start >= 40 and (best is None or y - start > best[1] - best[0]):
                best = (start, y)
            start = None
    if not best:
        return None
    top, bottom = best
    columns = [x for x in range(width) if sum(1 for y in range(top, bottom, 2) if pixels[x, y] < 60) * 2 > (bottom - top) * 2 // 3]
    if len(columns) < 40:
        return None
    return (columns[0], top, columns[-1] + 1, bottom)


def outlined_choice(image):
    """One closed accent outline in the page, never a filled blue tile or a page-wide text fallback.

    Conversation focus uses a one-pixel rounded border, unlike list focus. This is a visual test reader,
    not message ownership evidence: destructive journeys still verify their exact item and confirmation.
    Ambiguous or clipped outlines are unavailable.
    """
    rgb = image.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    # The dark focus fill is38/53/79; only the brighter border forms the outline.
    blue = {(x, y) for y in range(40, height - 30) for x in range(width)
            if pixels[x, y][0] < 190 and pixels[x, y][1] < 215 and pixels[x, y][2] > 140
            and pixels[x, y][2] > pixels[x, y][0] + 25 and pixels[x, y][2] > pixels[x, y][1] + 15}
    choices = []
    while blue:
        first = blue.pop()
        component, pending = {first}, [first]
        while pending:
            x, y = pending.pop()
            for dx, dy in ((-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)):
                point = x + dx, y + dy
                if point in blue:
                    blue.remove(point); component.add(point); pending.append(point)
        left = min(x for x, _ in component); right = max(x for x, _ in component)
        top = min(y for _, y in component); bottom = max(y for _, y in component)
        w, h = right - left + 1, bottom - top + 1
        if w < 40 or h < 24 or left == 0 or right == width - 1 or top <= 40 or bottom >= height - 31:
            continue
        if len(component) > w * h // 4:
            continue
        # Both opposite horizontal/vertical edges must be present. A blue underline or photo detail is insufficient.
        xs = range(left + w // 4, right - w // 4 + 1)
        ys = range(top + h // 4, bottom - h // 4 + 1)
        if any(sum((x, y) in component for x in xs) * 5 < len(xs) * 4 for y in (top, bottom)):
            continue
        if any(sum((x, y) in component for y in ys) * 5 < len(ys) * 4 for x in (left, right)):
            continue
        choices.append((left + 2, top + 2, right - 1, bottom - 1))
    return choices[0] if len(choices) == 1 else None



def filled_focus_rows(image):
    """Wide rows in the shell's exact focus fill; callers must refuse multiple candidates."""
    rgb = image.convert("RGB")
    pixels = rgb.load()
    width, height = rgb.size
    fills = {(38, 53, 79), (27, 33, 43)}  # shell_theme_styles: dark and light focus
    lines = []
    for y in range(40, height - 30):
        hits = [x for x in range(width) if pixels[x, y] in fills]
        if len(hits) > width // 2 and hits[-1] - hits[0] + 1 >= 160:
            lines.append(y)
    # A line through long text (a two-line row's title) is less than half fill: a gap of up to GAP such lines
    # inside a band does not split it (2026-11-28: the band was the countdown line alone, the title cut off).
    GAP = 14
    bands, start = [], None
    for index, y in enumerate(lines):
        if start is None:
            start = y
        if index + 1 == len(lines) or lines[index + 1] - y > GAP + 1:
            if 24 <= y + 1 - start <= 90:
                bands.append((0, start, width, y + 1))
            start = None
    return bands


def read_focused(image):
    """The words of the focused row: the dark band(s) between the title bar and the softkey bar, or the accent-blue
    choice of an open drop-down."""
    outline = outlined_choice(image)
    if outline:
        return read(image.crop(outline))
    rows = filled_focus_rows(image)
    if rows:
        return read(image.crop(rows[0])) if len(rows) == 1 else ""
    grey = image.convert("L")
    def shade(top, bottom):
        values = sorted(grey.crop((20, top + 3, grey.width - 20, bottom - 3)).tobytes())
        return values[len(values) // 2]
    # a toast is a dark band too, but a lighter grey than the focused row (73 against 32 on the phone)
    middle = [(top, bottom) for top, bottom in dark_bands(grey)
              if top > 30 and bottom < grey.height - 30 and shade(top, bottom) < 50]
    middle += [band for band in accent_bands(image) if band[0] > 30 and band[1] < grey.height - 30]
    tile = dark_tile(grey)
    found = []
    with tempfile.TemporaryDirectory(prefix="journey-read-") as tmp:
        for index, (top, bottom) in enumerate(middle):
            band = ImageOps.invert(grey.crop((0, top, grey.width, bottom)))
            pictures = [(band.resize((grey.width * 3, (bottom - top) * 3), Image.LANCZOS), ("6", "11"))]
            # a short label alone in a wide band ("PIN") is misread; cut the band to its text, with a margin
            inner = grey.crop((6, top + 4, grey.width - 6, bottom - 4))
            box = inner.point(lambda v: 255 if v > 140 else 0).getbbox()
            if box:
                text = inner.crop((max(0, box[0] - 12), 0, min(inner.width, box[2] + 12), inner.height))
                padded = Image.new("L", (text.width + 40, text.height + 24), text.getpixel((1, 1)))
                padded.paste(text, (20, 12))
                padded = ImageOps.invert(padded)
                pictures += [(padded.resize((padded.width * scale, padded.height * scale), Image.LANCZOS), ("7", "6"))
                             for scale in (2, 3)]
            for number, (picture, modes) in enumerate(pictures):
                path = Path(tmp) / f"{index}-{number}.png"
                picture.save(path)
                for mode in modes:
                    found.append(subprocess.run(["tesseract", str(path), "-", "--psm", mode], capture_output=True, text=True).stdout)
        if tile:                                             # a grid's focused tile: its name under the icon
            left, top, right, bottom = tile
            name = ImageOps.invert(grey.crop((left, top + (bottom - top) * 3 // 5, right, bottom)))
            for scale, mode in ((6, "6"), (4, "6"), (4, "7"), (3, "7")):
                path = Path(tmp) / f"tile-{scale}-{mode}.png"
                padded = Image.new("L", (name.width + 24, name.height + 16), name.getpixel((1, 1)))
                padded.paste(name, (12, 8))
                padded.resize((padded.width * scale, padded.height * scale), Image.LANCZOS).save(path)
                found.append(subprocess.run(["tesseract", str(path), "-", "--psm", mode], capture_output=True, text=True).stdout)
    return "\n".join(normal(line) for text in found for line in text.splitlines() if normal(line))


def page_shade(image):
    """How light the page is: the median grey (0 black .. 255 white) of the area between title and softkeys."""
    grey = image.convert("L")
    values = sorted(grey.crop((0, grey.height // 5, grey.width, grey.height * 4 // 5)).tobytes())
    return values[len(values) // 2]


def shows(text, word):
    """WORD stands in TEXT (what read() gave) as whole words: spaces inside it may be read or not ("= 42", "=42"),
    but it does not match inside a longer number or word ("42" is not in "142" or "4.25"). A lone "1" may be read as
    "l" ("1 attachment" read "lattachment", 2026-11-29)."""
    pattern = r"\s*".join("[1l]" if part == "1" else re.escape(part) for part in normal(word).split())
    return re.search(r"(?<![a-z0-9.,])" + pattern + r"(?![a-z0-9])(?![.,][0-9])", text) is not None


def seen(text, words):
    """Which of WORDS are not shown in TEXT."""
    return [word for word in words if not shows(text, word)]


def parse_keys(spec):
    """'28:900,6,108' -> [(28, 0.9), (6, 0.35), (108, 0.35)]; a bare code waits 350 ms."""
    keys = []
    for part in str(spec).replace(",", " ").split():
        code, colon, wait = part.partition(":")
        if not code.isdigit() or (colon and not wait.isdigit()) or not 0 <= int(code) <= 0x2FF:
            raise ValueError(f"bad key: {part!r}")
        keys.append((int(code), int(wait or 350) / 1000))
    return keys


def only_newest(before, after, made):
    """The files a journey made (AFTER minus BEFORE): exactly MADE of them, each sorting after everything that was
    there before (camera names sort by time), so 'the newest MADE' on a screen are these and nothing else."""
    new = sorted(set(after) - set(before))
    if len(new) != made or set(before) - set(after):
        raise JourneyError(f"expected {made} new files and none lost: {len(new)} new, {len(set(before) - set(after))} lost")
    if before and new[0] <= max(before):
        raise JourneyError("a new file does not sort after the existing ones; the newest on screen may not be the test's")
    return new


MENU = ("Phone", "Messages", "Contacts", "Terminal", "Files", "Settings", "Camera", "Gallery", "Clock", "Music",
        "Calculator", "Note", "Recorder")         # the Menu's stock order: pages of nine (docs/ui/menu.md)


class Phone:
    def __init__(self, publishing=False):
        self.folder = Path(tempfile.mkdtemp(prefix="phone-journey-"))
        self.shots = 0
        self.publishing, self.published, self.last = publishing, [], None
        spec = importlib.util.spec_from_file_location("fb2png", TOOLS / "fb2png.py")
        self.fb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fb)
        self.steps = []
        self.photos_taken = []          # take_photos: removed at the journey's end if still there (photos_left)

    def ssh(self, command, binary=False, timeout=60, stdin=None):
        result = subprocess.run([str(FLIP), "ssh", command], capture_output=True, timeout=timeout,
                                input=stdin.encode() if stdin is not None else None)
        if result.returncode:
            error = JourneyError(f"the phone refused: {command.split()[0]}")
            error.returncode, error.stdout = result.returncode, result.stdout
            raise error
        return result.stdout if binary else result.stdout.decode(errors="replace")

    def keys(self, spec):
        for code, wait in parse_keys(spec):
            if subprocess.run([sys.executable, str(TOOLS / "key-send.py"), str(code)], capture_output=True).returncode:
                raise JourneyError("a key could not be sent")
            time.sleep(wait)

    def lid(self, closed, wait=1.5):
        """Close or open the flip (the hall switch, key 252, as the lid itself reports it), then wait WAIT seconds."""
        if subprocess.run([sys.executable, str(TOOLS / "key-send.py"), "252", "1" if closed else "0"],
                          capture_output=True).returncode:
            raise JourneyError("the lid switch could not be sent")
        time.sleep(wait)

    def hold(self, code, seconds):
        """Press CODE, keep it down SECONDS, release (End held: the Power menu)."""
        for value in (1, 0):
            if subprocess.run([sys.executable, str(TOOLS / "key-send.py"), str(code), str(value)], capture_output=True).returncode:
                raise JourneyError("a key could not be sent")
            if value:
                time.sleep(seconds)

    def burst(self, code, times, gap):
        """TIMES presses of CODE, GAP seconds apart, timed on the phone itself: keys() sends each key over the cable,
        which cannot be quicker than the cable (a finger can)."""
        device = 3 if code == 252 else 1 if code in (114, 115, 116, 212) else 2        # as tools/key-send.py
        press = b"".join(struct.pack("<IIHHi", 0, 0, kind, key, value)
                         for v in (1, 0) for kind, key, value in ((1, code, v), (0, 0, 0)))
        blob = base64.b64encode(press).decode()
        self.ssh(f"t=$(mktemp); echo {blob} | base64 -d > $t; i=0; while [ $i -lt {int(times)} ]; do "
                 f"cat $t > /dev/input/event{device}; sleep {float(gap)}; i=$((i+1)); done; rm -f $t")

    def screen(self):
        info = self.ssh("/usr/local/bin/fbkeys info /dev/fb0").strip()
        raw = self.folder / "screen.raw"
        raw.write_bytes(self.ssh("cat /dev/fb0", binary=True))
        self.shots += 1
        png = self.folder / f"screen-{self.shots:03d}.png"
        subprocess.run([sys.executable, str(TOOLS / "fb2png.py"), str(raw), str(png), info], check=True, capture_output=True)
        raw.unlink()
        self.last = png
        return Image.open(png)

    def publish(self, label, caption):
        """Mark the screen just read (the last expect) for the tracked gallery: LABEL for its file name, CAPTION for
        its README row. Only screens of the journey's own synthetic data."""
        if not re.fullmatch(r"[a-z0-9-]+", label) or "|" in caption or "\n" in caption:
            raise ValueError("a publish label is lower-case words with dashes; a caption is one line without |")
        if self.publishing and self.last and label not in [kept_label for _, kept_label, _, _ in self.published]:
            kept = self.folder / f"publish-{len(self.published):02d}-{label}.png"
            shutil.copy(self.last, kept)
            self.published.append((time.strftime("%Y%m%d-%H%M%S"), label, caption, kept))

    def expect(self, *words, timeout=8.0, absent=()):
        """Wait until the screen shows every one of WORDS (and none of ABSENT); the step is recorded."""
        deadline = time.monotonic() + timeout
        while True:
            text = read(self.screen())
            missing, present = seen(text, words), [word for word in absent if shows(text, word)]
            if not missing and not present:
                self.steps.append("saw " + ", ".join(repr(w) for w in words))
                return
            if time.monotonic() > deadline:
                problem = [f"not seen: {w!r}" for w in missing] + [f"still shown: {w!r}" for w in present]
                raise JourneyError("; ".join(problem))
            time.sleep(0.6)

    def keep_saved_draft(self):
        """New message offers a saved draft first ("Open saved draft?", since 2026-11-18): Cancel keeps it as it is
        (the person's, or another run's: never this journey's to open)."""
        try:
            self.expect("Open saved draft?", timeout=3)
        except JourneyError:
            return
        self.keys(f"{RIGHT_SOFT}:1500")
        self.steps.append("a saved draft was offered: Cancel kept it")

    def boot_id(self):
        """The running boot's id; None while the phone cannot be reached."""
        try:
            return self.ssh("cat /proc/sys/kernel/random/boot_id", timeout=15).strip()
        except (JourneyError, subprocess.TimeoutExpired):
            return None

    def come_back(self, before, what, seconds=300):
        """Wait until the phone runs another boot than BEFORE (a boot id), and commit it as the development host must:
        a boot left uncommitted is restarted by the dead-man after 10 minutes (2026-11-22: power's restart was, and
        cut the next journey off)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            now = self.boot_id()
            if now and now != before:
                subprocess.run([str(FLIP), "commit"], capture_output=True, timeout=120)
                return now
            time.sleep(5)
        raise JourneyError(f"the phone did not come back {what} within {seconds} s")

    BURST = "/run/flip-journey-burst"

    def watch_start(self, seconds):
        """Keep frames of the main display on the phone, every 0.25 s for at most SECONDS, each only when it differs
        from the one before (a toast stays 2.5 s; one screen read here takes about 3 s, so expect() can miss it).
        watch_find() stops it and reads them."""
        self.ssh(f"rm -rf {self.BURST}; mkdir -m 700 {self.BURST}; nohup sh -c '"
                 f"d={self.BURST}; i=0; end=$(( $(date +%s) + {int(seconds)} )); "
                 "while [ $(date +%s) -lt $end ] && [ ! -e $d/stop ]; do head -c 327680 /dev/fb0 > $d/next; "
                 "if [ $i = 0 ] || ! cmp -s $d/next $d/$((i - 1)); then mv $d/next $d/$i; i=$((i + 1)); fi; "
                 "sleep 0.25; done; touch $d/done' >/dev/null 2>&1 </dev/null &")

    def watch_find(self, word):
        """Stop the frames watch_start() keeps and read them in order; True as soon as one shows WORD."""
        try:
            self.ssh(f"touch {self.BURST}/stop; i=0; while [ ! -e {self.BURST}/done ] && [ $i -lt 40 ]; do "
                     "sleep 0.1; i=$((i + 1)); done")
            count = int(self.ssh(f"ls {self.BURST} | grep -c '^[0-9]*$'; true").strip() or 0)
            for i in range(count):
                raw = self.ssh(f"cat {self.BURST}/{i}", binary=True)
                image = Image.frombytes("RGBA", (256, 320), raw, "raw", "BGRA").convert("RGB").crop((0, 0, 240, 320))
                if shows(read(image), word):
                    self.last = self.folder / f"brief-{self.shots:03d}.png"
                    image.save(self.last)
                    self.steps.append(f"saw {word!r} (briefly shown)")
                    return True
            return False
        finally:
            self.ssh(f"rm -rf {self.BURST}")

    PARSERS = "/run/flip-journey-parsers"
    PARSER_WATCH = r"""
import glob, os, sys, time
out, end, seen = sys.argv[1], time.monotonic() + float(sys.argv[2]), set()
while time.monotonic() < end and not os.path.exists(out + "/stop"):
    for d in glob.glob("/proc/[0-9]*"):
        try:
            if os.readlink(d + "/exe") != "/usr/local/bin/flip-ffmpeg":
                continue
            status = dict(l.split(":", 1) for l in open(d + "/status").read().splitlines() if ":" in l)
            memory = [l.split()[3] for l in open(d + "/limits") if l.startswith("Max address space")][0]
        except (OSError, IndexError):
            continue
        seen.add(" ".join((status["Uid"].split()[0], status["Gid"].split()[0], status["Groups"].strip() or "-",
                           status["NoNewPrivs"].strip(), status["CapEff"].strip(), memory)))
    time.sleep(0.005)
open(out + "/seen", "w").write("".join(s + "\n" for s in sorted(seen)))
"""

    def parsers_start(self, seconds):
        """Note the identity of every media parser (flip-ffmpeg) that runs in the next SECONDS: user, group,
        groups, no-new-privileges, effective capabilities, address-space limit. parsers_seen() stops and reads."""
        self.ssh(f"rm -rf {self.PARSERS}; mkdir -m 700 {self.PARSERS}; cat > {self.PARSERS}/watch.py", stdin=self.PARSER_WATCH)
        self.ssh(f"nohup python3 {self.PARSERS}/watch.py {self.PARSERS} {int(seconds)} >/dev/null 2>&1 </dev/null &")

    def parsers_seen(self):
        try:
            self.ssh(f"touch {self.PARSERS}/stop; i=0; while [ ! -e {self.PARSERS}/seen ] && [ $i -lt 50 ]; do "
                     "sleep 0.1; i=$((i + 1)); done")
            return [line.split() for line in self.ssh(f"cat {self.PARSERS}/seen 2>/dev/null; true").splitlines() if line]
        finally:
            self.ssh(f"rm -rf {self.PARSERS}")

    def expect_brief(self, word, seconds):
        """WORD shown, perhaps only briefly, within SECONDS from now."""
        self.watch_start(seconds)
        time.sleep(seconds)
        if not self.watch_find(word):
            raise JourneyError(f"not seen: {word!r} (every frame of {seconds} s read)")

    def expect_focus(self, *words, timeout=5.0):
        """Wait until the focused row shows WORDS: what OK would act on."""
        deadline = time.monotonic() + timeout
        while True:
            missing = seen(read_focused(self.screen()), words)
            if not missing:
                self.steps.append("focus on " + ", ".join(repr(w) for w in words))
                return
            if time.monotonic() > deadline:
                raise JourneyError("the focus is not on: " + ", ".join(repr(w) for w in missing))
            time.sleep(0.6)

    def open_app(self, name, wait=2000):
        """From Home, open NAME through the Menu in its stock order: its page (Right past the last column), its
        place (a digit), and OK only once the focus is read on it."""
        place = MENU.index(name)
        self.home()
        self.keys(f"{OK}:1500")
        self.expect("Menu", "Open")
        for _ in range(place // 9):
            self.keys(f"{digit('3')}:300,{RIGHT}:700")
        self.keys(f"{digit(str(place % 9 + 1))}:500")
        self.expect_focus(name)
        self.keys(f"{OK}:{wait}")

    def focus_option(self, name, unless=(), limit=10):
        """Move down a menu or list until the focused row shows NAME (and none of UNLESS, e.g. "all" to tell Delete
        from Delete all); the count of rows above it does not matter."""
        for _ in range(limit):
            focused = read_focused(self.screen())
            if shows(focused, name) and not any(shows(focused, word) for word in unless):
                self.steps.append(f"focus on {name!r}")
                return
            self.keys(f"{DOWN}:350")
        raise JourneyError(f"no row {name!r} within {limit} rows")

    LISTEN_STOP = "/run/flip-journey-listen.stop"

    def listen(self, seconds):
        """Watch the phone itself for SECONDS: did the audio service play anything, did the vibrator run? Twenty
        times a second the vibrator's `activate` (1 while it runs; its `state` stays 0 on this phone), five times a
        second the audio service's own status (the generation of the playback in progress, 0 when there is none).
        It ends after SECONDS, or as soon as LISTEN_STOP appears on the phone (listening() writes it).
        Returns (sounded, vibrated). Both are proven able to say yes by the journey that uses them."""
        out = self.ssh(f"""rm -f {self.LISTEN_STOP}; python3 - <<'PY'
import os, subprocess, time
sound = buzz = False
count = 0
end = time.monotonic() + {int(seconds)}
while time.monotonic() < end and not os.path.exists('{self.LISTEN_STOP}'):
    buzz = buzz or open('/sys/class/leds/vibrator/activate').read().strip() == '1'
    if count % 4 == 0:
        status = subprocess.run(['flip-audio-native', 'status'], capture_output=True, text=True).stdout
        if ' generation=' not in status:
            raise SystemExit('the audio service did not answer')
        sound = sound or ' generation=0 ' not in status
    count += 1
    time.sleep(0.05)
print(int(sound), int(buzz))
PY""", timeout=int(seconds) + 30).split()
        return out[0] == "1", out[1] == "1"

    @contextlib.contextmanager
    def listening(self, seconds):
        """The watch of listen() running beside the block, for SECONDS at most and two seconds past the block's end
        (what the block caused may still be going on); afterwards the dictionary holds "sounded" and "vibrated"."""
        heard = {}
        def watch():
            try:
                heard["sounded"], heard["vibrated"] = self.listen(seconds)
            except (JourneyError, subprocess.TimeoutExpired) as problem:
                heard["problem"] = problem
        watcher = threading.Thread(target=watch)
        watcher.start()
        time.sleep(1.5)                                    # the watch is running on the phone before anything happens
        try:
            yield heard
            time.sleep(2)
        finally:
            try:
                self.ssh(f": > {self.LISTEN_STOP}")
            except (JourneyError, subprocess.TimeoutExpired):
                pass                                       # the watch then ends at its own time
            watcher.join()
            self.ssh(f"rm -f {self.LISTEN_STOP}; true")
        if "problem" in heard:
            raise JourneyError(f"the phone could not be watched: {heard['problem']}")

    def volume_put(self, value):
        """The one volume as Settings sets it: the stored value and the audio service told the same number."""
        held = self.setting("volume")
        self.setting_put("volume", (held[0] if held else "600", f"{int(value)}\n".encode()))
        status = self.ssh(f"flip-audio-native volume {int(value)} >/dev/null 2>&1; flip-audio-native status")
        if f" volume={int(value)} " not in status:
            raise JourneyError("the audio service did not take the volume")

    def call_log(self):
        """The identities of the calls in the phone's log, newest first."""
        return [row.split("\t")[0] for row in self.ssh("flip-call-log list-ui 0 2>/dev/null; true").splitlines() if row.strip()]

    def conversations(self):
        """The rows of the phone's conversation list, newest first, as fields."""
        return [row.split("\t") for row in self.ssh("flip-message threads-ui 2>/dev/null; true").splitlines() if row.strip()]

    def missed_call(self, hold=22):
        """The far end calls and hangs up unanswered: a new newest row in the call log, the rest as it was. Voice
        calls its own leg "connected" about 3 s after dialling and the phone rings about 13 s after it (measured), so
        held 22 s the phone rings some 10 s. Calls to the line do not always arrive: three tries. Returns the row's
        identity."""
        before = self.call_log()
        for attempt in range(3):
            far_end("call", "--ring", "30", "--hold", str(hold))
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and (self.call_log() + [""])[0] in before + [""]:
                time.sleep(3)
            if (self.call_log() + [""])[0] not in before + [""]:
                break
        now = self.call_log()
        if not now or now[0] in before or now[1:1 + len(before)] != before[:len(now) - 1]:
            raise JourneyError("no new call reached the phone's call log, or the log changed otherwise")
        return now[0]

    def far_end_text(self, first_word):
        """The far end texts FIRST_WORD and two random words; waits until it heads the conversation list. Returns
        (the text, the conversation's identity)."""
        text = f"{first_word} {words()}"
        far_end("send-text", text)
        deadline = time.monotonic() + 120
        while True:
            listed = self.conversations()
            if listed and any(text in field for field in listed[0]):
                return text, listed[0][0]
            if time.monotonic() > deadline:
                raise JourneyError("the far end's text did not reach the phone")
            time.sleep(4)

    CALL_KEY, MESSAGES_KEY = 231, 30

    def call_history_select(self):
        """Home, Call history, its Options, Select: the list in select mode, the newest call focused."""
        self.home()
        self.keys(f"{self.CALL_KEY}:1500,{LEFT_SOFT}:2000")
        self.expect("Call history", "Options", "Open")
        self.keys(f"{LEFT_SOFT}:1200")
        self.expect("Options")
        self.focus_option("Select")
        self.keys(f"{OK}:1500")
        self.expect("Call history", "Select", "Back", absent=("Open",))

    def messages_select(self, text):
        """Home, Messages with TEXT heading the list and focused, its Options, Select: the list in select mode."""
        self.home()
        self.keys(f"{self.MESSAGES_KEY}:2500")
        self.expect("Messages", "Options", "Open", text)
        self.expect_focus(text)                                        # the first row: the far-end line's conversation
        self.keys(f"{LEFT_SOFT}:1200")
        self.expect("Options", "New")
        self.focus_option("Select")
        self.keys(f"{OK}:1500")
        self.expect("Messages", "Select", "Back", absent=("Open",))

    def delete_ticked(self, ticks, question, count, label=None, caption=None):
        """In a list's select mode with the first row focused: tick TICKS rows from the top, Options, Delete, the
        question and its count read (and published when a label is given: it shows no number or name), confirmed.
        Call history groups consecutive calls of one number in one row (stock's rule): a journey's own calls from the
        far-end line are one row, and COUNT ("3 calls") is what makes sure the row holds its calls and no older one:
        a different count stops the journey before anything is deleted."""
        for row in range(ticks):
            self.keys(f"{OK}:900")
            self.expect("Deselect")
            if row + 1 < ticks:
                self.keys(f"{DOWN}:500")
        self.keys(f"{LEFT_SOFT}:1200")
        self.expect("Options", "Delete")
        text = read(self.screen())                                     # every row ticked (the list held only these):
        if not (shows(text, "Select all") or shows(text, "Deselect all")):          # Deselect all, as it should
            raise JourneyError("not seen: 'Select all' or 'Deselect all'")
        self.focus_option("Delete")
        self.keys(f"{OK}:1500")
        self.expect(question, count, "Cancel")
        if label:
            self.publish(label, caption)
        self.keys(f"{LEFT_SOFT}:300")
        self.expect_brief("deleted", 10)

    # as Settings writes them: a number with its line end, a name without one
    SOUNDS = {"call_sound": b"0\n", "message_tone": b"none", "call_vibration": b"0\n", "message_vibration": b"0\n",
              "timer_sound": b"0\n", "timer_vibrate": b"0\n"}

    def _setting_request(self, operation, name, held=None):
        if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', name):
            raise JourneyError('Invalid setting name; no request sent')
        request = {'op': operation, 'name': name}
        if operation == 'write':
            if not isinstance(held, (tuple, list)) or len(held) not in (2, 3) or not isinstance(held[1], bytes):
                raise JourneyError('Invalid setting snapshot; no request sent')
            mode, data = held[:2]
            owner = held[2] if len(held) == 3 else None
            if not isinstance(mode, str) or not re.fullmatch(r'[0-7]{1,4}', mode) or len(data) > 1024 * 1024 or \
                    (owner is not None and (not isinstance(owner, str) or not re.fullmatch(r'[0-9]+:[0-9]+', owner))):
                raise JourneyError('Invalid setting metadata; no request sent')
            request['held'] = [mode, base64.b64encode(data).decode(), owner]
        code = 0
        try:
            raw = self.ssh('python3 -I -c ' + shlex.quote(SETTING_REMOTE) + ' /etc/flip /usr/local/lib/flip',
                           stdin=json.dumps(request))
        except subprocess.TimeoutExpired as error:
            raise SettingOutcomeUnknown('Setting transport timed out; outcome unknown, never retried') from error
        except JourneyError as error:
            code = getattr(error, 'returncode', None)
            raw = getattr(error, 'stdout', b'')
        try:
            if isinstance(raw, bytes): raw = raw.decode('utf-8', 'strict')
            if len(raw) > 2 * 1024 * 1024 or '\0' in raw or len(raw.strip().splitlines()) != 1:
                raise ValueError('invalid setting response')
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result: raise ValueError('duplicate field')
                    result[key] = value
                return result
            reply = json.loads(raw, object_pairs_hook=unique)
            expected = {'status', 'held'} if operation == 'read' and code == 0 else {'status'} if code == 0 else {'status', 'error'}
            if not isinstance(reply, dict) or set(reply) != expected: raise ValueError('invalid setting response')
            if code != 0 and not isinstance(reply.get('error'), str): raise ValueError('invalid setting error')
            if code == 3 and reply['status'] == 'unconfirmed':
                raise SettingUnconfirmed('Setting publication/removal is unconfirmed; never retried')
            if code == 1 and reply['status'] == 'failed':
                raise JourneyError('Setting request refused before acknowledgement')
            if code != 0 or reply['status'] != 'ok': raise ValueError('unexpected setting outcome')
            if operation != 'read': return None
            value = reply['held']
            if value is None: return None
            if not isinstance(value, list) or len(value) != 3 or not isinstance(value[0], str) or \
                    not re.fullmatch(r'[0-7]{1,4}', value[0]) or not isinstance(value[2], str) or \
                    not re.fullmatch(r'[0-9]+:[0-9]+', value[2]): raise ValueError('invalid setting snapshot')
            data = base64.b64decode(value[1], validate=True)
            if len(data) > 1024 * 1024: raise ValueError('setting exceeds limit')
            return (value[0], data, value[2])
        except (SettingUnconfirmed, JourneyError):
            raise
        except Exception as error:
            raise SettingOutcomeUnknown('Setting reply is unavailable or malformed; outcome unknown, never retried', code) from error

    def setting(self, name):
        """Bounded regular/no-follow snapshot: (mode, bytes, numeric owner), or absent. Unknown is an error."""
        return self._setting_request('read', name)

    def setting_put(self, name, held):
        """Restore through the installed shared writer, or unlink and sync. No retry after uncertainty."""
        self._setting_request('remove' if held is None else 'write', name, held)

    def _restore_settings(self, held, attempted):
        """One compensation per attempted setting; a failed/uncertain compensation is never retried."""
        errors = []
        for name in reversed(attempted):
            try:
                self.setting_put(name, held[name])
                if self.setting(name) != held[name]:
                    raise JourneyError("Restored setting snapshot differs")
            except BaseException as failed:
                errors.append((name, failed))
        return errors

    @contextlib.contextmanager
    def silent(self):
        """Quiet settings temporarily, with independent exact restoration after partial setup or interruption.

        Every snapshot is read before any mutation. A possibly published setup request is compensated once,
        never retried. Failures keep their original exception and all restoration errors; none means success.
        This cannot restore settings after SIGKILL, host loss or a phone reboot that terminates the journey.
        """
        held = {name: self.setting(name) for name in self.SOUNDS}
        attempted, problem, phase = [], None, "setup"
        try:
            for name, value in self.SOUNDS.items():
                attempted.append(name)                 # before publication can become uncertain
                quiet = (held[name][0], value, held[name][2]) if held[name] else ("600", value, None)
                self.setting_put(name, quiet)
            phase = "body"
            self.steps.append("ringtone, message tone, timer sound and vibration off for the test")
            yield
        except BaseException as failed:
            problem = failed
            if phase == "setup":
                problem.silent_setup_outcome = ("unconfirmed" if isinstance(failed, SettingUnconfirmed) else
                    "unknown" if not type(failed) is JourneyError else "failed")
                problem.add_note("Quiet-mode setup " + problem.silent_setup_outcome +
                                 "; the test body did not run")
        finally:
            errors = self._restore_settings(held, attempted)
        if errors:
            message = "NOT PUT BACK on the phone: the sound settings " + ", ".join(
                name + " (" + type(error).__name__ + ")" for name, error in errors)
            if problem is None:
                problem = next((error for _, error in errors if not isinstance(error, Exception)), None)
                if problem is None:
                    problem = JourneyError(message)
            problem.silent_restore_errors = tuple(errors)
            problem.add_note(message)
        if problem is not None:
            raise problem
        self.steps.append("the sound settings are back as they were, byte for byte")

    CAMERA = "/var/lib/flip/media/DCIM/Camera"

    def take_photos(self, count):
        """COUNT photos taken with the phone's own camera, as a user takes them. Returns (the folder's names before,
        the new names): the new ones are checked to be the newest, so "the newest COUNT" on a screen are these."""
        before = self.files(self.CAMERA)
        self.open_app("Camera", wait=4000)
        self.expect("Capture", "Gallery", timeout=12)
        for taken in range(1, count + 1):
            self.keys(f"{OK}:300")
            deadline = time.monotonic() + 15
            while len(self.files(self.CAMERA)) < len(before) + taken:
                if time.monotonic() > deadline:
                    raise JourneyError("the camera saved no photo")
                time.sleep(1)
            time.sleep(1.5)
        self.home()
        made = only_newest(before, self.files(self.CAMERA), count)
        self.photos_taken += made
        self.steps.append(f"{count} photo{'s' if count > 1 else ''} taken with the camera; the newest in the folder")
        return before, made

    def photos_left(self):
        """The journey's own photos (take_photos) still in the camera folder, removed; how many. A journey removes its
        photos itself through the UI; this is for a run that stopped before it could (2026-11-28: select_delete's
        three photos stayed after it failed, and its next run refused a folder too full)."""
        left = [name for name in self.photos_taken if name in self.files(self.CAMERA)
                and re.fullmatch(r"[A-Za-z0-9_.-]+", name)]
        if left:
            self.ssh("cd " + self.CAMERA + " && rm -f -- " + " ".join(shlex.quote(name) for name in left))
        return len(left)

    def files(self, folder):
        """The names in a folder of the phone (never printed by this tool); none while the folder does not exist yet
        (a fresh install: the apps make their folders when they first save)."""
        return [name for name in self.ssh(f"[ ! -e {folder} ] || ls -1 {folder}").splitlines() if name]

    def home(self):
        self.keys(f"{END}:1200")

    def close(self, keep):
        if keep:
            print(f"  last screens kept in {self.folder} (private)")
        else:
            shutil.rmtree(self.folder, ignore_errors=True)


GALLERY = TOOLS.parent / "screenshots"


def gallery_section(day, started, ended, name, rows):
    """The README block of one journey's published screens."""
    lines = [f"### {started}–{ended} · on-phone journey `{name}`: PASS", "", "| Screen | Main display |", "| --- | --- |"]
    lines += [f"| {caption} | ![{label}]({filename}) |" for caption, label, filename in rows]
    return "\n".join(lines) + "\n"


DAY_INTRO = ("On-phone journeys (tools/acceptance/phone-journey): real keys, the real framebuffer. Only screens of the\n"
             "journeys' own synthetic data are kept here; lists with real numbers or names, real photos and the Wi-Fi name are not.\n")


def gallery_insert(body, block):
    """A day's curated text (screenshots/curated.json) with BLOCK put first: after the day's introduction, before
    its earlier sections. An empty day gets the introduction."""
    if not body.strip():
        return DAY_INTRO + "\n" + block.rstrip("\n") + "\n"
    lines = body.rstrip("\n").split("\n")
    first = next((i for i, line in enumerate(lines) if line.startswith("### ")), len(lines))
    head = lines[:first]
    while head and not head[-1].strip():
        head.pop()
    return "\n".join(head + [""] + block.rstrip("\n").split("\n") + ([""] + lines[first:] if first < len(lines) else [])) + "\n"


def gallery_remove(body, name):
    """A day's curated text without the section of journey NAME (from its heading to the next one)."""
    lines, kept, skipping = body.split("\n"), [], False
    for line in lines:
        if line.startswith("### "):
            skipping = line.endswith(f"on-phone journey `{name}`: PASS")
        if not skipping:
            kept.append(line)
    text = "\n".join(kept).rstrip("\n") + "\n"
    return "" if text == DAY_INTRO else text


def publish(phone, name, started, ended):
    """Move a passed journey's marked screens into the gallery, in place of its earlier run's (the gallery keeps
    current screens, not every run); its section goes into the day's curated text and the gallery's one writer
    (tools/screenshots-index.py) rewrites the README."""
    if not phone.published:
        return 0
    curated_file, runs_file = GALLERY / "curated.json", GALLERY / "journeys.json"
    curated = json.loads(curated_file.read_text()) if curated_file.exists() else {}
    runs = json.loads(runs_file.read_text()) if runs_file.exists() else {}
    earlier = runs.get(name)
    if earlier:                                              # its earlier run: the pictures and the section go
        for filename in earlier["files"]:
            (GALLERY / filename).unlink(missing_ok=True)
        if earlier["day"] in curated:
            curated[earlier["day"]] = gallery_remove(curated[earlier["day"]], name)
            if not curated[earlier["day"]]:
                del curated[earlier["day"]]
    rows = []
    for stamp, label, caption, kept in phone.published:
        filename = f"{stamp}-journey-{name.replace('_', '-')}-{label}-main.png"
        shutil.copy(kept, GALLERY / filename)
        rows.append((caption, label, filename))
    day = time.strftime("%Y-%m-%d")
    curated[day] = gallery_insert(curated.get(day, ""), gallery_section(day, started[:5], ended[:5], name, rows))
    runs[name] = {"day": day, "files": [filename for _, _, filename in rows]}
    curated_file.write_text(json.dumps(curated, indent=2, ensure_ascii=False) + "\n")
    runs_file.write_text(json.dumps(runs, indent=2, sort_keys=True) + "\n")
    subprocess.run([sys.executable, str(TOOLS / "screenshots-index.py")], check=True)
    return len(rows)


def load(name):
    path = HERE / "journeys" / f"{name}.py"
    if not path.is_file():
        raise SystemExit(f"no such journey: {name}")
    spec = importlib.util.spec_from_file_location(f"journey_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ringer_changed(phone, before):
    """None when the ringer mode is what it was before the journey; else it is put back (the journeys' settings writer)
    and the journey fails with what happened. On 2026-11-26 the phone was found in Normal (sounds off) after the runs
    of the day before, and no run had said so."""
    try:
        after = phone.setting("ringer_mode")
        if after == before:
            return None
        phone.setting_put("ringer_mode", before)
    except (JourneyError, OSError, subprocess.SubprocessError):
        # the phone unreachable (a journey that restarts it): said beside the result, never instead of it
        return "the ringer mode could not be read after the journey (the phone was not reachable); check it"
    return "the journey left the ringer mode changed; it is put back"


def main(argv):
    names = sorted(p.stem for p in (HERE / "journeys").glob("*.py"))
    if not argv or argv[0] == "--list":
        print("\n".join(names))
        return 0
    publishing = "--publish" in argv
    argv = [name for name in argv if name != "--publish"]
    if not shutil.which("tesseract"):
        raise SystemExit("tesseract is not installed on this host")
    failed = 0
    for name in argv:
        module, phone, error = load(name), Phone(publishing), None
        started = time.strftime("%H:%M:%S")
        ringer = phone.setting("ringer_mode")       # the phone stays Silent outside an audible journey
        try:
            phone.home()
            module.run(phone)
        except (JourneyError, subprocess.SubprocessError) as problem:
            error = problem
        finally:
            try:
                phone.home()
            except JourneyError:
                pass
            changed = ringer_changed(phone, ringer)
            try:
                photos = phone.photos_left()
            except (JourneyError, subprocess.SubprocessError):
                photos = -1
            if photos:
                left = (f"{photos} of its test photos were left in the camera folder (removed now)" if photos > 0
                        else "its test photos could not be checked or removed")
                changed = f"{changed}; {left}" if changed else left
            if changed and not error:
                error = JourneyError(changed)
            elif changed:
                error.add_note(changed)
        for step in phone.steps:
            print(f"  {step}")
        ended = time.strftime("%H:%M:%S")
        said = "; ".join([str(error), *getattr(error, "__notes__", ())]) if error else ""   # notes too (silent())
        print(f"{'FAIL' if error else 'PASS'}  {name}  (on the phone, {started}-{ended})" + (f": {said}" if error else ""))
        if publishing and not error:
            print(f"  {publish(phone, name, started, ended)} screens published in screenshots/")
        phone.close(keep=bool(error))
        failed += bool(error)
    return failed


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    import journey                      # one copy of this module: the journeys import it by name
    sys.exit(journey.main(sys.argv[1:]))
