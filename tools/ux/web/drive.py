#!/usr/bin/env python3
"""Stand in for flip-ui: run flip-web and give it commands.
  drive.py OUT WIDTH HEIGHT FLIP_WEB PROGRAM... < COMMANDS
Commands, one a line: open TEXT | file PATH (a file handed over) | go N | point X Y | click | scroll DX DY | key CODE | fill TEXT | enter TEXT | zoom N |
extension N ID (enum fweb_extension_do) | answer 1|0 NUMBER | media N (enum fweb_media_do) |
notified NUMBER 1|0 | account N ID | speaker 1|0 (none: as in a call; what is played goes to OUT/sound.raw) | wait SECONDS |
until loaded|field|ready SECONDS | shot NAME (OUT/NAME.bgrx) | cpu (what each thread used since the last one) | cover SECONDS (no ACK: the page is hidden). Prints what flip-web says."""
import array, glob, mmap, os, select, socket, struct, subprocess, sys, threading, time
MAGIC, SIZE = 0x46574231, 20 + 2048
NAMES = {1: "ready", 2: "frame", 3: "title", 4: "address", 5: "loading", 6: "field", 7: "state", 8: "ended", 9: "extension", 10: "ask", 11: "notice",
         12: "sound", 13: "media", 14: "notification", 15: "account", 16: "device", 17: "theirs"}
ACK, OPEN, GO, POINT, CLICK, SCROLL, KEY, FILL, ZOOM, REST, CLOSE, EXTENSION, ANSWER, SPEAKER, MEDIA, NOTIFIED, ACCOUNT, FILE = range(64, 82)
out, w, h, web, program = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5:]
mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
fd = os.memfd_create("page"); os.ftruncate(fd, w * h * 4)
pixels = mmap.mmap(fd, w * h * 4)
child = subprocess.Popen([web, str(theirs.fileno()), str(fd), str(w), str(h), *program], pass_fds=(theirs.fileno(), fd))
theirs.close()
start, frames, last, hidden, page = time.time(), 0, {}, False, b""
def say(kind, a=0, b=0, c=0, text=""): mine.send(struct.pack("<IIiii2048s", MAGIC, kind, a, b, c, text.encode()[:2047]))
speaker = [True]; spoken = open(out + "/sound.raw", "wb")
def play(end):                  # flip-audiod's stream: 48 kHz stereo S16 at its own pace
    end.sendall(b"READY\n"); begun, played = time.time(), 0
    while speaker[0] and (data := end.recv(1920, socket.MSG_WAITALL)):
        spoken.write(data); spoken.flush(); played += len(data)
        begun = max(begun, time.time() - .1 - played / 192000); time.sleep(max(0, begun + played / 192000 - time.time()))
    end.close()
def pump(seconds, until=None):
    global frames, page
    end = time.time() + seconds
    while time.time() < end:
        if not select.select([mine], [], [], max(0, min(.2, end - time.time())))[0]: continue
        data = mine.recv(SIZE)
        if not data: sys.exit("flip-web is gone")
        _, kind, a, b, c, text = struct.unpack("<IIiii2048s", data); name = NAMES[kind]; text = text.split(b"\0")[0].decode()
        if name == "frame":
            frames += 1; page = pixels[:]
            if not hidden: say(ACK)
            continue
        if name != "loading" or a in (0, 5): print(f"{time.time() - start:6.2f} {name} {a} {b} {c} {text}", flush=True)
        last[name] = (a, b, c, text)
        if name == "sound" and a and speaker[0]:
            ours, given = socket.socketpair(); threading.Thread(target=play, args=(ours,), daemon=True).start()
            mine.sendmsg([struct.pack("<IIiii2048s", MAGIC, SPEAKER, 1, 0, 0, b"")], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [given.fileno()]))]); given.close()
        if until == "loaded" and name == "loading" and not a: return
        if until == "field" and name == "field" and a: return
        if until == name: return
    if until: print(f"{time.time() - start:6.2f} NOT {until}")
spent = {}
def cpu():
    now, used = {}, {}
    for task in glob.glob("/proc/[0-9]*/task/[0-9]*/stat"):
        try:
            with open(task) as f: head, _, tail = f.read().rpartition(")")
            with open(task[:-4] + "status") as f: uid = f.read().split("Uid:")[1].split()[0]
        except (OSError, IndexError): continue
        if int(uid) != os.getuid(): continue
        ticks = sum(map(int, tail.split()[11:13])); now[task] = ticks
        name = head.partition("(")[2]; used[name] = used.get(name, 0) + ticks - spent.get(task, 0)
    spent.clear(); spent.update(now)
    top = sorted(((v / 100, k) for k, v in used.items() if v > 4), reverse=True)
    print(f"{time.time() - start:6.2f} cpu {sum(used.values()) / 100:.1f} s:", ", ".join(f"{k} {v:.1f}" for v, k in top[:14]), flush=True)
for line in sys.stdin:
    word, _, rest = line.rstrip("\n").partition(" "); n = [int(x) for x in rest.split() if x.lstrip("-").isdigit()]
    if not word or word[0] == "#": continue
    if word == "open": say(OPEN, text=rest)
    elif word == "file":
        with open(rest, "rb") as f: mine.sendmsg([struct.pack("<IIiii2048s", MAGIC, FILE, 0, 0, 0, os.path.basename(rest).encode())], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [f.fileno()]))])
    elif word == "go": say(GO, *n)
    elif word == "point": say(POINT, n[0], n[1], 1)
    elif word == "click": say(CLICK)
    elif word == "scroll": say(SCROLL, *n)
    elif word == "key": say(KEY, *n)
    elif word in ("fill", "enter"): say(FILL, a=word == "enter", text=rest)
    elif word == "zoom": say(ZOOM, *n)
    elif word == "extension": n, _, rest = rest.partition(" "); say(EXTENSION, int(n), text=rest)
    elif word == "answer": say(ANSWER, *n)
    elif word == "media": say(MEDIA, *n)
    elif word == "notified": say(NOTIFIED, *n)
    elif word == "account": n, _, rest = rest.partition(" "); say(ACCOUNT, int(n), text=rest)
    elif word == "speaker": speaker[0] = bool(n[0])
    elif word == "cpu": cpu()
    elif word == "wait": before = frames; pump(float(rest)); print(f"{time.time() - start:6.2f} {frames - before} pictures in {rest} s")
    elif word == "until": what, seconds = rest.split(); pump(float(seconds), what)
    elif word == "cover": hidden = True; before = frames; pump(float(rest)); hidden = False; print(f"covered: {frames - before} pictures"); say(ACK)
    elif word == "shot":
        pump(.3); open(f"{out}/{rest}.bgrx", "wb").write(page)
    else: sys.exit("what is " + line)
say(CLOSE); pump(12, "ended"); child.wait(3)
