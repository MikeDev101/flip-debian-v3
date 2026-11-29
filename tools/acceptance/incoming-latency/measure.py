#!/usr/bin/python3 -B
"""Run on the phone: how long from the radio adapter publishing an incoming call until the main display shows
something new (the call page). Screen review D6 asked for it on the phone. Prints one line of JSON:
{"event_ms": ..., "screen_ms": ..., "latency_ms": ...} (monotonic milliseconds), or {"error": ...}.

The adapter's call snapshot (/run/flip-modem.sock.calls: its pid, then one "+FLIPCALL: state,direction,index,
number" line per call, replaced whole by a rename; what the interface follows) is polled every 2 ms for a call in
state 4 (incoming) or 5 (waiting); the displayed framebuffer page (FBIOGET_VSCREENINFO's yoffset: the interface pans between pages) is
read every 4 ms over the rows that change when a call page appears. Nothing is written anywhere; no number is
printed. The screen is also sampled on every poll before the call, so a screen that changed before the poll saw
the snapshot (the interface is told by inotify, sooner than a 2 ms poll) counts as "within one poll", not as the
next change. The page shown afterwards is kept in /run/flip-latency-shown.raw (root only, on tmpfs) for the journey
to read its words, then removed by it. Ends after SECONDS (argument, default 90) without an incoming call."""
import fcntl
import json
import os
import struct
import sys
import time

CALLS, FB = "/run/flip-modem.sock.calls", "/dev/fb0"
FBIOGET_VSCREENINFO = 0x4600
LINE, ROWS = 1024, (40, 300)               # bytes per row; the content rows between the title and the softkeys


def now_ms():
    return time.monotonic() * 1000


def displayed(fb):
    info = fcntl.ioctl(fb, FBIOGET_VSCREENINFO, bytes(160))
    yoffset = struct.unpack_from("I", info, 20)[0]          # xres, yres, xres_virtual, yres_virtual, xoffset, yoffset
    os.lseek(fb, (yoffset + ROWS[0]) * LINE, os.SEEK_SET)
    return os.read(fb, (ROWS[1] - ROWS[0]) * LINE)


def incoming(snapshot):
    """A call in the snapshot in state 4 (incoming) or 5 (waiting): '+FLIPCALL: <state>,<direction>,<index>,...'."""
    for line in snapshot.splitlines():
        if line.startswith("+FLIPCALL:") and "idle" not in line:
            fields = line.split(":", 1)[1].split(",")
            if fields and fields[0].strip() in ("4", "5"):
                return True
    return False


def identity(path):
    try:
        st = os.stat(path)
        return st.st_ino, st.st_mtime_ns
    except OSError:
        return None


def keep(fb):
    """The whole page shown after the call arrived, for the journey to read (root only, tmpfs)."""
    info = fcntl.ioctl(fb, FBIOGET_VSCREENINFO, bytes(160))
    os.lseek(fb, struct.unpack_from("I", info, 20)[0] * LINE, os.SEEK_SET)
    page = os.read(fb, 320 * LINE)
    fd = os.open("/run/flip-latency-shown.raw", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(page)


def main():
    limit = now_ms() + 1000 * float(sys.argv[1] if len(sys.argv) > 1 else 90)
    fb = os.open(FB, os.O_RDONLY)
    seen = identity(CALLS)
    previous, previous_at = displayed(fb), now_ms()
    while now_ms() < limit:
        current = identity(CALLS)
        if current != seen:
            seen = current
            try:
                with open(CALLS) as calls:
                    snapshot = calls.read()
            except OSError:
                snapshot = ""
            if incoming(snapshot):
                event_at = now_ms()
                while now_ms() < event_at + 10000:
                    screen = displayed(fb)
                    if screen != previous:
                        shown = now_ms()
                        early = shown - event_at < 1 and previous_at < event_at
                        keep(fb)
                        print(json.dumps({"event_ms": round(event_at, 1), "screen_ms": round(shown, 1),
                                          "latency_ms": round(shown - event_at, 1),
                                          "within_one_poll": early, "poll_ms": round(event_at - previous_at, 1)}))
                        return 0
                    time.sleep(0.004)
                print(json.dumps({"error": "the screen did not change within 10 s of the incoming call"}))
                return 1
        previous, previous_at = displayed(fb), now_ms()
        time.sleep(0.002)
    print(json.dumps({"error": "no incoming call within the time given"}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
