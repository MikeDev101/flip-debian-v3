#!/usr/bin/python3 -IB
"""Stand-in for the stock camera producer, for tests of flip-camera (the owner) and of the Camera screen.
Speaks the real protocol on the inherited descriptors. Like the real one it handles commands in order, finishes a
capture it has started even when told to stop, and exits afterwards. STUB_MODE: save (default) | fail | die |
stuck | save-exit; STUB_DELAY: seconds a capture takes; STUB_LOG: every command received, one per line."""
import mmap, os, signal, socket, struct, sys, time

MAGIC, READY, FRAME, ACK, SHUTTER, SAVED, CLOSE, ERROR = 0x46434131, 1, 2, 3, 4, 5, 6, 7
FORMAT = "<IIIi256s"
control = socket.socket(fileno=int(os.environ["FLIP_CAMERA_CONTROL_FD"]))
mode, delay = os.environ.get("STUB_MODE", "save"), float(os.environ.get("STUB_DELAY", "0"))
stopping, capturing = [], []


def stop(*_):
    """Like the real one: idle, it leaves at once; capturing, it finishes the capture first."""
    stopping.append(1)
    if not capturing:
        log("exit"); os._exit(0)




def log(text):
    if os.environ.get("STUB_LOG"):
        with open(os.environ["STUB_LOG"], "a") as out: out.write(text + "\n")


pixels = mmap.mmap(int(os.environ["FLIP_CAMERA_PIXELS_FD"]), 240 * 320 * 4)


def send(kind, sequence, status=0, path=b""):
    if kind == FRAME:                                      # every frame a different colour (XRGB)
        pixels[:] = struct.pack("<I", 0xFF000000 | (sequence * 0x010305 & 0xFFFFFF)) * (240 * 320)
    control.send(struct.pack(FORMAT, MAGIC, kind, sequence, status, path))


signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == "stuck" else stop)
log(f"pid {os.getpid()}")
send(READY, 0); frame = 1; send(FRAME, frame)
while not stopping:
    try: data = control.recv(struct.calcsize(FORMAT))
    except InterruptedError: continue
    if not data: break
    _, kind, sequence, _, _ = struct.unpack(FORMAT, data)
    log({ACK: "ack", SHUTTER: "shutter", CLOSE: "close"}.get(kind, str(kind)) + f" {sequence}")
    if kind == CLOSE: break
    if kind == ACK:
        frame += 1; send(FRAME, frame); continue
    if kind != SHUTTER: sys.exit(14)
    if mode == "die": os._exit(3)
    if mode == "stuck": time.sleep(600)
    capturing.append(1)
    end = time.monotonic() + delay                         # a capture in progress is not interruptible
    while time.monotonic() < end: time.sleep(max(0, min(.05, end - time.monotonic())))
    if mode in ("fail", "full"):                                     # with a path, as a careless producer might: it must not be trusted
        junk = os.path.join(os.environ["FLIP_CAMERA_PHOTO_DIR"], "..", "not-a-photo")
        open(junk, "wb").close()
        send(SAVED, sequence, 28 if mode == "full" else 13, junk.encode()); log("failed"); capturing.clear(); continue
    path = os.path.join(os.environ["FLIP_CAMERA_PHOTO_DIR"], f"Photo_{sequence:04d}_{os.getpid()}.jpg")   # the real one names by time
    with open(path + ".tmp", "wb") as out: out.write(b"\xff\xd8synthetic\xff\xd9"); out.flush(); os.fsync(out.fileno())
    os.rename(path + ".tmp", path); log("stored")
    if mode == "save-exit":                                # two messages left behind, then gone
        frame += 1; send(FRAME, frame); send(SAVED, sequence, 0, path.encode()); os._exit(0)
    send(SAVED, sequence, 115 if mode == "unconfirmed" else 0, path.encode())
    capturing.clear()
log("exit")
