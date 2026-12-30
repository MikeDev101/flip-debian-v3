#!/usr/bin/env python3
"""Stands in for flip-browser (FLIPUI_WEB) in tests and captures: the protocol of build/tools/flip-web-protocol.h with
pages it draws itself, no Firefox. FLIP_WEB_STUB: page (default), slow (never ready), gone (ends after the first
picture), ask (an extension wants to be added), notify (a page asks
whether it may, and does), sound (a page plays a song), killed (it ends while it
is at rest, as for lack of memory), slowend (it takes 3 s to end), signed (a Mozilla account is signed in, with two devices). Every command it gets goes to FLIP_WEB_STUB_LOG. A click in the box opens a field; "secret" its kind."""
import time
import mmap, os, socket, struct, sys
from PIL import Image, ImageDraw, ImageFont

READY, FRAME, TITLE, ADDRESS, LOADING, FIELD, STATE, ENDED, EXTENSION, ASK, NOTICE, SOUND, MEDIA, NOTIFICATION, ACCOUNT, DEVICE, THEIRS = range(1, 18)
NAMES = dict(zip(range(64, 82), "ack open go point click scroll key fill zoom rest close extension answer speaker media notified account file".split()))
FORMAT = "<IIiii2048s"
width, height = int(sys.argv[3]), int(sys.argv[4])
control, pixels = socket.socket(fileno=int(sys.argv[1])), mmap.mmap(int(sys.argv[2]), width * height * 4)
control.setblocking(True)
kind, log = os.environ.get("FLIP_WEB_STUB", "page"), os.environ.get("FLIP_WEB_STUB_LOG")


def say(what, a=0, b=0, c=0, text=""):
    control.send(struct.pack(FORMAT, 0x46574231, what, a, b, c, text.encode()))


def tell():
    if not extensions: say(EXTENSION)
    for at, (name, flags) in enumerate(sorted(extensions.items())): say(EXTENSION, at, len(extensions), flags, f"{name.split()[0].lower()}@example\t{name}")


def font(size, bold=False):
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else ""), size)


def draw(typed):
    page = Image.new("RGB", (width, height), "white"); d = ImageDraw.Draw(page)
    d.rectangle((0, 0, width, 34), fill="#1c5d4b"); d.text((10, 8), "Harbour News", "white", font(15, True))
    d.rounded_rectangle((8, 42, width - 9, 66), 4, outline="#888"); d.text((14, 47), typed or "Search the news", "black" if typed else "#777", font(12))
    d.text((8, 76), "The old lighthouse\nopens again in May", "black", font(17, True), spacing=4)
    d.rectangle((8, 126, width - 9, 196), fill="#9cc4d9"); d.rectangle((8, 176, width - 9, 196), fill="#42738a")
    d.polygon([(112, 178), (118, 138), (128, 138), (134, 178)], fill="white"); d.rectangle((116, 130, 130, 138), fill="#c0392b")
    d.text((8, 204), "Volunteers finished the last\nrepairs this week. Visitors can\nclimb all 212 steps again.", "#222", font(12), spacing=4)
    d.polygon([(x, y) for x, y in ((px, py), (px, py + 14), (px + 4, py + 10), (px + 10, py + 10))], fill="white", outline="black")
    pixels[:] = page.convert("RGBA").tobytes("raw", "BGRA")
    say(FRAME)


def account():
    say(ACCOUNT, 1 if signed else 0, text="mara@example.org" if signed else "")
    if not signed: return
    for at, (takes, name) in enumerate(((1, "Mara's laptop"), (1, "Tablet"), (0, "Old television"))): say(DEVICE, at, 3, takes, f"id{at}\t{name}")
    for at, page in enumerate(("https://tides.example/may\tTide tables for May\tMara's laptop", "https://bread.example/\tA loaf in one hour\tTablet")): say(THEIRS, at, 2, 0, page)


def play(state):
    say(MEDIA, state, 3, text="Evening tide\tThe Harbour Band"); say(SOUND, 1 if state == 1 else 0)


signed = kind == "signed"
extensions = {} if kind == "none" else {"Ad blocker": 7, "Dark pages": 3, "Password keeper": 6}
px, py, typed, drawn = width // 2, height // 3, "", False
if kind != "slow":
    say(READY)
    if signed: account()
while True:
    data, given, _, _ = socket.recv_fds(control, 4096, 1)
    if not data:
        break
    _, what, a, b, c, text = struct.unpack(FORMAT, data); name, text = NAMES[what], text.split(b"\0")[0].decode()
    for fd in given:
        if name == "file": text += " " + os.read(fd, 40).decode(errors="replace").split("\n")[0]
        os.close(fd)
    if log and name != "ack":
        with open(log, "a") as f:
            f.write(" ".join([name, str(a), str(b), str(c), text]).strip() + "\n")
    if kind == "slow" and name != "close": continue
    if name == "close":
        if kind == "slowend": time.sleep(3)
        break
    if name == "ack" and kind == "gone":
        sys.exit(1)
    if name == "rest" and a and kind == "killed":
        sys.exit(1)
    if name in ("open", "file"):
        address, title = ("file:///var/lib/flip-web/received/x", text.split(" ")[0]) if name == "file" else ("https://news.example/harbour", "Harbour News")
        say(LOADING, 40); say(ADDRESS, text=address); say(TITLE, text=title); say(STATE, 0, 0, 1)
        if kind != "loading":
            say(LOADING, 0)
        drawn = True; draw(typed)
        if kind == "sound": play(1)
        if kind == "notify": say(ASK, 1, 1, text="news.example\tAllow")
        if kind == "ask": say(ASK, 1, text="Add Password keeper\tAdd\tAccess your data for all websites\tInput data to the clipboard\tDisplay notifications to you")
    elif name == "point":
        px, py = a, b
        if drawn: draw(typed)
    elif name == "click" and 42 <= py <= 66:
        say(FIELD, 1, 1 if kind == "secret" else 0, 1, typed)
    elif name == "click":
        say(STATE, 1, 0, 1)                      # a link: Back leads somewhere now
    elif name == "go" and a == 0:
        say(STATE, 0, 1, 1)
    elif name == "go" and a == 4:
        say(STATE, 0, 0, 2); say(FIELD, 0)
    elif name == "extension":
        which = next((n for n in extensions if text == n.split()[0].lower() + "@example"), None)
        if a == 1: say(STATE, 1, 0, 1); drawn = True; draw(typed)
        if a in (2, 3) and which: extensions[which] = extensions[which] ^ 1
        if a == 5 and which: del extensions[which]
        if a in (0, 2, 3, 5): tell()
    elif name == "answer" and kind == "notify":
        if a: say(NOTIFICATION, 7, 1, text="Ferry delayed\tThe 17:40 leaves at 18:10\tnews.example")
    elif name == "media" and a < 2:
        play(1 if a == 0 else 2)
    elif name == "account":
        if a == 2: signed = False
        if a == 3: say(NOTICE, text="Sent to Mara's laptop")
        if a in (0, 2): account()
    elif name == "answer":
        say(NOTICE, text="Password keeper added" if a else "Not added")
    elif name == "fill":
        typed = text; draw(typed)
say(ENDED)
