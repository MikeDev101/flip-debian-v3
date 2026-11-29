#!/usr/bin/env python3
"""Decode this phone's stock UI tones for the native PCM player; output is private.

Usage: extract-ui-tones.py PRODUCT_IMAGE OUTPUT_DIRECTORY [SET]  (product partition image, as build/extract-android-rt.sh cuts it)
       extract-ui-tones.py --check OUTPUT_DIRECTORY [SET]
SET is ui (default), ringtones or notifications. Reads /media/audio/SET/<Name>.ogg with debugfs (read-only, no
mount) and writes <name>.wav, 48 kHz mono s16le (the loudspeaker is mono; 48 kHz is the stream rate in use).
Requires host debugfs and ffmpeg. No proprietary audio belongs in git.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import wave

# set -> stock file -> our name, expected seconds (ui: the stock UI tones;
# ringtones and notifications: decoded lengths of this product image)
TONES = {"ui": {"LowBattery.ogg": ("low_battery", 0.497)},
         "ringtones": {name + ".ogg": (name, seconds) for name, seconds in (
             ("Bloom", 12.931), ("Blove", 25.0), ("Chocolate", 10.266), ("Crown", 17.998), ("Dots", 8.96),
             ("Flow", 11.781), ("Fountain", 8.699), ("Fresh", 21.656), ("Incoming", 6.743), ("Primary", 5.486),
             ("Rounded", 25.704), ("Silvery", 14.184), ("Staircase", 6.322), ("Thought", 16.327), ("Vaca", 7.773))},
         "notifications": {name + ".ogg": (name, seconds) for name, seconds in (
             ("Arcade", 1.202), ("Bells", 3.109), ("Code", 2.064), ("Complete", 1.829), ("Echoed", 1.228),
             ("Gemi", 1.437), ("Guitar", 1.698), ("Microtri", 0.653), ("Paint", 2.351), ("Pop", 2.717),
             ("Popup", 0.758), ("Success", 1.829), ("Wrinkle", 2.926))}}


def extract(image, destination, tones="ui"):
    destination = Path(destination); destination.mkdir(parents=True, exist_ok=True)
    # Decode everything first, check the whole set, then publish each file by rename on the same filesystem,
    # so an interrupted run never leaves a partial tone that the build would accept.
    with tempfile.TemporaryDirectory(prefix=".ui-tones-", dir=destination.parent) as work:
        for stock, (name, _) in TONES[tones].items():
            data = subprocess.run(["debugfs", "-R", f"cat /media/audio/{tones}/{stock}", str(image)],
                                  capture_output=True, check=True).stdout
            if not data.startswith(b"OggS"):
                raise ValueError(f"stock {tones} tone not found in the product image: {stock}")
            target = Path(work) / (name + ".wav")
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "ogg", "-i", "pipe:0", "-map_metadata", "-1",
                            "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", "-f", "wav", str(target)], input=data, check=True)
            target.chmod(0o644)
        check(work, tones)
        for name, _ in TONES[tones].values():
            os.replace(Path(work) / (name + ".wav"), destination / (name + ".wav"))


def check(directory, tones="ui"):
    for name, seconds in TONES[tones].values():
        with wave.open(str(Path(directory) / (name + ".wav"))) as source:
            length = source.getnframes() / source.getframerate()
            if source.getnchannels() != 1 or source.getsampwidth() != 2 or source.getframerate() != 48000 or abs(length - seconds) > 0.02:
                raise ValueError(f"invalid stock {tones} tone: {name}")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[3:] and sys.argv[3] not in TONES:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--check":
        try:
            check(*sys.argv[2:])
        except (OSError, EOFError, wave.Error, ValueError):
            raise SystemExit(1)
    else:
        extract(*sys.argv[1:])
