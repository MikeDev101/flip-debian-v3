#!/usr/bin/env python3
"""The status bar's network type (LTE) follows the Mobile data switch: gone within 1.5 s of switching it off in
Settings, back within 1.5 s of switching it on, the signal's bars there all the time. The real interface (qemu-arm) on
synthetic fixtures; its framebuffer is watched while it runs.  test_status_label.py [FLIP_UI]"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
BINARY = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/gui/flip-ui").resolve()
KEYS = "28,7,28,28,108,108,108,28:1500,28:2500,28:2500"        # Settings, Network, Mobile network; data off, on


def lit(frame, rows):
    """White pixels where the signal's picture is (x 130-157) in these rows of the main display."""
    return sum(frame[y * 1024 + x * 4:y * 1024 + x * 4 + 3] == b"\xff\xff\xff" for y in rows for x in range(130, 158))


def main():
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, capture_output=True)
        settings, frame, switch = work / "settings", work / "fb0", work / "settings/mobile_data"
        settings.mkdir()
        shutil.copy("/bin/sleep", work / "flip-rild")                        # the status must name a running flip-rild
        radio = subprocess.Popen([work / "flip-rild", "60"])
        (work / "status").write_text("%d 1 1 7 99 3\n" % radio.pid)
        run = subprocess.Popen(["qemu-arm", str(BINARY)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={
            **os.environ, "FLIPUI_FAKEFB": str(frame), "FLIPUI_FAKEFB1": str(work / "fb1"), "FLIPUI_MOCK": str(work / "mock"),
            "FLIP_CONTACTS": str(work / "contacts"), "FLIP_SETTINGS_DIR": str(settings), "FLIP_DEVICE_DIR": str(work / "device"),
            "FLIPUI_MODEM_STATUS": str(work / "status"), "FLIPUI_KEYSCRIPT": KEYS, "FLIPUI_EXIT_AFTER": "14"})
        value, since, shown, delays, bars = 1, None, False, [], True
        try:
            while run.poll() is None:
                now, pixels = time.monotonic(), frame.read_bytes() if frame.exists() else b""
                if len(pixels) < 18 * 1024:
                    continue
                label = lit(pixels, range(2, 7)) > 10                         # only the label is as high as this
                shown = shown or label
                bars = bars and (not shown or lit(pixels, range(12, 16)) > 0)
                try:
                    current = int(switch.read_text())
                except (OSError, ValueError):                                 # not saved yet, or being replaced
                    current = value
                if shown and current != value:
                    value, since = current, now
                if since is not None and label == bool(value):
                    delays.append(now - since)
                    since = None
                time.sleep(0.02)
        finally:
            for process in (run, radio):
                process.kill()
                process.wait()
    good = shown and bars and since is None and len(delays) == 2 and max(delays) < 1.5
    print("status label: %s (shown %s, bars stay %s, off and on after %s s)" % (
        "OK" if good else "FAILED", shown, bars, ", ".join("%.2f" % d for d in delays) or "no change"))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
