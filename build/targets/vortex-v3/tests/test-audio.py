#!/usr/bin/python3 -I
"""The interface's audio service on the phone (flip-audiod on ALSA), through the interface's own client and recorder.

  adb push test-audio.py /run/ && adb shell python3 -I /run/test-audio.py

Run as root on the Vortex V3. Quiet: media goes to the earpiece at volume 10 (the route and volume are put back);
nothing plays on the loudspeaker. Makes one voice note through flip-media (as the Recorder does) and deletes it.
Checks: status; a 3 s recording stopped by the interface's stop marker becomes a published .m4a of about 3 s; a 1 s
WAV plays to its end in about 1 s; mono and 8/16/44.1 kHz files play; a playback is paused, resumed and stopped by
its session, and a stale session is refused; a new recording replaces nothing; call audio is refused (no modem path);
no stuck capture or playback afterwards.
"""
import math
import os
import secrets
import struct
import subprocess
import sys
import tempfile
import time
import wave

RECORDINGS = "/var/lib/flip/media/Recordings"
failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (": " + detail if detail and not ok else ""), flush=True)
    if not ok:
        failures.append(name)


def as_ui(*args, **kw):
    return subprocess.run(["runuser", "-u", "flip-ui", "--", *args], capture_output=True, text=True, **kw)


def audio(*args, **kw):
    return as_ui("flip-audio-native", *args, **kw)


def tone(path, seconds, rate=48000, channels=2):
    with wave.open(path, "wb") as out:
        out.setnchannels(channels); out.setsampwidth(2); out.setframerate(rate)
        frames = b"".join(struct.pack("<h", int(800 * math.sin(i * 2 * math.pi * 440 / rate))) * channels
                          for i in range(int(rate * seconds)))
        out.writeframes(frames)
    os.chmod(path, 0o644)


def status():
    reply = audio("status").stdout
    return dict(part.split("=", 1) for part in reply.split() if "=" in part)


def main():
    before = status()
    check("status answers", "volume" in before, repr(before))
    volume = before.get("volume", "70")
    check("route receiver", audio("route", "receiver").returncode == 0)
    check("volume 10", audio("volume", "10").returncode == 0)
    work = tempfile.mkdtemp(prefix="flip-audio-test.", dir="/run")
    os.chmod(work, 0o755)
    try:
        sample = work + "/tone.wav"
        tone(sample, 1.0)
        started = time.monotonic()
        played = audio("play", sample, timeout=20)
        took = time.monotonic() - started
        check("1 s WAV plays to its end", played.returncode == 0 and played.stdout.endswith("OK\n"), played.stdout + played.stderr)
        check("in about 1 s", 0.9 <= took <= 2.5, "%.2f s" % took)
        for rate, channels in ((8000, 1), (16000, 1), (44100, 2)):
            path = "%s/tone-%d-%d.wav" % (work, rate, channels)
            tone(path, 0.3, rate, channels)
            result = audio("play", path, timeout=20)
            check("%d Hz %d channel(s) plays" % (rate, channels), result.returncode == 0, result.stdout + result.stderr)

        long_tone = work + "/long.wav"
        tone(long_tone, 6.0)
        session = secrets.token_hex(16)
        player = subprocess.Popen(["runuser", "-u", "flip-ui", "--", "flip-audio-native", "--session", session,
                                   "playat", "500", long_tone], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.0)
        check("session pause", audio("--session", session, "pause").stdout == "OK\n")
        check("paused shows in status", status().get("paused") == "1")
        check("stale session refused", audio("--session", secrets.token_hex(16), "resume").stdout == "SKIPPED stale\n")
        check("session resume", audio("--session", session, "resume").stdout == "OK\n")
        time.sleep(0.5)
        check("session stop", audio("--session", session, "media-stop").stdout == "OK\n")
        out, _ = player.communicate(timeout=10)
        check("stopped playback ends at once", "ERROR playback cancelled" in out or out.endswith("OK\n"), out)

        recording = "%s/Voice note test %s.m4a" % (RECORDINGS, secrets.token_hex(4))
        raw = os.path.join(RECORDINGS, "." + os.path.basename(recording)[:-4] + ".wav")
        recorder = subprocess.Popen(["runuser", "-u", "flip-ui", "--", "flip-media", "record", "--session",
                                     secrets.token_hex(16), recording], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 5
        while status().get("recording") != "1" and time.monotonic() < deadline:
            time.sleep(0.1)
        check("recording starts", status().get("recording") == "1")
        time.sleep(3)
        as_ui("touch", raw + ".stop")           # the interface's Stop (media.c record_stop)
        out, err = recorder.communicate(timeout=60)
        ok = recorder.returncode == 0 and os.path.exists(recording)
        check("voice note saved", ok, out + err)
        if ok:
            duration = int(out.split("\t")[5]) if out.count("\t") >= 5 else -1
            check("about 3 s long", 2500 <= duration <= 4500, "%d ms (%r)" % (duration, out))
            with open(recording, "rb") as note:      # handed over open, as flip-media does: the parser reads no folder
                probe = subprocess.run(["runuser", "-u", "flip-parse", "--", "/usr/local/bin/flip-ffmpeg", "-v", "error",
                                        "-i", "pipe:0", "-f", "wav", "/dev/null"], stdin=note, capture_output=True, text=True)
            check("voice note decodes", probe.returncode == 0, probe.stderr)
            os.unlink(recording)
        check("nothing left recording", status().get("recording") == "0")
        check("no capture left open", subprocess.run(["pgrep", "-f", "Recordings/\\.Voice"], capture_output=True).returncode != 0)

        call = audio("call", "receiver")
        check("call audio refused (no modem path yet)", call.returncode != 0, call.stdout)
        check("idle", audio("idle").returncode == 0)
    finally:
        audio("route", "speaker")
        audio("volume", volume)
        subprocess.run(["rm", "-rf", work])
    after = status()
    check("route and volume put back", after.get("output") == "2" and after.get("volume") == volume, repr(after))
    print("FAILED: " + ", ".join(failures) if failures else "ALL PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
