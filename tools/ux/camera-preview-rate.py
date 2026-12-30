#!/usr/bin/env python3
"""On the phone, as root, with no camera in use:  camera-preview-rate.py PRODUCER [SECONDS] [PHOTOS_DIR]
Runs a camera producer (flip-camera-v4l2) without the interface: previews per second and its processor time. Pictures are
thrown away, unless PHOTOS_DIR is given: then one photo is taken into it at the end, and its time shown."""
import mmap, os, re, socket, struct, subprocess, sys, time
from pathlib import Path

header = next(p for p in (Path(__file__).with_name("flip-camera-protocol.h"), Path(__file__).parents[2] / "build/tools/flip-camera-protocol.h") if p.exists()).read_text()
number = lambda name: int(re.search(r"\b%s\s*=?\s*\(?(0x[0-9a-fA-F]+|\d+)" % name, header).group(1), 0)
MAGIC = number("FCAM_MAGIC"); WIDTH, HEIGHT = number("FCAM_WIDTH"), number("FCAM_HEIGHT")
names = re.search(r"enum[^{]*\{([^}]*FCAM_READY[^}]*)\}", header).group(1)
kinds, value = {}, -1
for item in re.sub(r"/\*.*?\*/", "", names, flags=re.S).split(","):
    if not item.strip(): continue
    name, _, given = item.partition("="); value = int(given, 0) if given.strip() else value + 1; kinds[name.strip()] = value
seconds, photos = float(sys.argv[2]) if len(sys.argv) > 2 else 6, sys.argv[3] if len(sys.argv) > 3 else None
mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET); memory = os.memfd_create("preview"); os.ftruncate(memory, WIDTH * HEIGHT * 4)
size = 16 + 256
child = subprocess.Popen([sys.argv[1]], pass_fds=(theirs.fileno(), memory),
                         env=dict(os.environ, FLIP_CAMERA_CONTROL_FD=str(theirs.fileno()), FLIP_CAMERA_PIXELS_FD=str(memory), FLIP_CAMERA_PHOTO_DIR=photos or "/nonexistent"))
theirs.close(); mine.settimeout(10)
say = lambda kind, sequence=0: mine.send(struct.pack("<IIIi", MAGIC, kinds[kind], sequence, 0).ljust(size, b"\0"))
used = lambda: sum(map(int, Path(f"/proc/{child.pid}/stat").read_text().rsplit(")")[1].split()[11:13])) / os.sysconf("SC_CLK_TCK")
frames, start, cpu, shot = 0, None, 0, None
while True:
    data = mine.recv(4096)
    if not data: sys.exit("the producer ended")
    _, kind, sequence, status = struct.unpack("<IIIi", data[:16])
    if kind == kinds["FCAM_ERROR"]: sys.exit(f"error {status}")
    if kind == kinds["FCAM_SAVED"]: print(f"photo: {time.time() - shot:.2f} s, status {status}"); break
    if kind != kinds["FCAM_FRAME"]: continue
    now = time.time()
    if start is None or now - start < 1.5 and not cpu: start = start or now; frames = 0; cpu = used() if now - start > 1.4 else 0; begin = now
    else: frames += 1
    say("FCAM_ACK", sequence)
    if cpu and shot is None and now - begin > seconds:
        print(f"{frames / (now - begin):.1f} previews a second, {100 * (used() - cpu) / (now - begin):.0f} % of one core")
        if not photos: break
        shot = now; say("FCAM_SHUTTER", 1)
say("FCAM_CLOSE"); child.wait(5)
