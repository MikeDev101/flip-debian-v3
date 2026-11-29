#!/usr/bin/env python3
"""Extract the two pictograms of stock's E-Label page (*#07#, Settings > About phone > E-Label) from this phone's
stock system image, for the interface's E-Label page (docs/ui/regulatory.md). Proprietary pictures: written into
build/android-rt (the phone's /opt/android/media/regulatory), never into git.

  extract-regulatory.py SYSTEM_IMAGE OUTDIR
  extract-regulatory.py --check OUTDIR        (exit 1 unless both pictures are there, whole, and not blank)

Reads /system/priv-app/TctSettings/TctSettings.apk with debugfs (read-only, no mount) and from it the two drawables
stock's tct_elabel_info.xml shows under the label's rows: res/drawable-mdpi-v4/audio_warning.png (the hearing-damage
warning) and res/drawable-mdpi-v4/trash_can.png (the crossed-out bin), 48 x 48 at mdpi, which is the stock display's
density (ro.sf.lcd_density=160): stock draws them at 48 x 48. Each is decoded with ffmpeg to the raw BGRA square the
interface's picture component reads (media_raw_read). Every file is checked before any is published, then each is
renamed into place, so an interrupted run never leaves a partial picture. Requires host debugfs and ffmpeg."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

APK = "/system/priv-app/TctSettings/TctSettings.apk"
SIDE = 48
PICTURES = {"audio_warning": "res/drawable-mdpi-v4/audio_warning.png", "trash_can": "res/drawable-mdpi-v4/trash_can.png"}


def extract(image, destination):
    apk = subprocess.run(["debugfs", "-R", f"cat {APK}", str(image)], capture_output=True, check=True).stdout
    try:
        archive = zipfile.ZipFile(io.BytesIO(apk))
        sources = {name: archive.read(member) for name, member in PICTURES.items()}
    except (zipfile.BadZipFile, KeyError) as error:
        raise ValueError(f"stock E-Label pictures not found in {APK} of the system image: {error}") from None
    destination = Path(destination); destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".regulatory-", dir=destination.parent) as work:
        for name, png in sources.items():
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"stock E-Label picture is not a PNG: {PICTURES[name]}")
            raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "png_pipe", "-i", "pipe:0", "-frames:v", "1",
                                  "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"], input=png, capture_output=True, check=True).stdout
            target = Path(work) / (name + ".bgra")
            target.write_bytes(raw); target.chmod(0o644)
        missing = check(work)
        if missing:
            raise ValueError("stock E-Label pictures of another size or blank: " + ", ".join(missing))
        for name in PICTURES:
            os.replace(Path(work) / (name + ".bgra"), destination / (name + ".bgra"))


def check(directory):
    """The pictures of DIRECTORY that are missing, of another size, or with nothing drawn ([] when complete)."""
    bad = []
    for name in PICTURES:
        try:
            raw = (Path(directory) / (name + ".bgra")).read_bytes()
        except OSError:
            raw = b""
        if len(raw) != SIDE * SIDE * 4 or not any(raw[3::4]):
            bad.append(name + ".bgra")
    return bad


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    if sys.argv[1] == "--check":
        sys.exit(1 if check(sys.argv[2]) else 0)
    try:
        extract(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"extract-regulatory: {error}")
