"""Shared by the Music host tests: private copies of the sources, synthetic audio, the fake-HAL daemon.
Nothing here touches the repository: every build happens in a temporary directory."""
import os
import runpy
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "journeys"))
import harness  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
send = runpy.run_path(str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"))["send"]   # the real client: it passes the file a request names
FFMPEG_ARM = ROOT / "build/tools/flip-ffmpeg"


PROTOCOL = ROOT / "tools/ux/audio-session-ownership"


# One more fault for the fake HAL of the host build: the last, short buffer of a stream fails (a song must not be
# reported played when its end was not). Added to the private copy only.
WRITE_FAULT = '    if (fake_fault("write_stream")) { fake_log("write_stream %u failed", n); return -1; }\n'
SHORT_FAULT = '    if (n < 1920 && fake_fault("write_short")) { fake_log("write_stream %u failed", n); return -1; }\n'


def daemon_source(directory):
    """A private copy of build/tools/flip-audiod.c (with the short-write fault) and the local headers it includes.
    MUSIC_AUDIOD=<file> tests that file instead (run_mutations.py passes mutated copies)."""
    target = Path(directory) / "build/tools/flip-audiod.c"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = Path(os.environ.get("MUSIC_AUDIOD") or ROOT / "build/tools/flip-audiod.c").resolve().read_text()
    if "write_short" not in text:
        if text.count(WRITE_FAULT) != 1:
            raise RuntimeError("flip-audiod.c: the fake HAL's write_stream fault line is not there once")
        text = text.replace(WRITE_FAULT, WRITE_FAULT + SHORT_FAULT)
    target.write_text(text)
    harness.copy_local_headers(target, Path(directory))
    return target


def build_daemon(directory):
    source = daemon_source(directory)
    binary = Path(directory) / "flip-audiod"
    subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", "-o", str(binary), str(source)], check=True)
    return binary


def build_helper(directory, host_test=True, extra=()):
    binary = Path(directory) / ("flip-music" if host_test else "flip-music-production")
    flags = ["-DFLIP_MUSIC_HOST_TEST"] if host_test else []
    source = os.environ.get("MUSIC_HELPER_SOURCE", str(HERE / "flip-music.c"))      # a mutated copy, for the mutation pass
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", *flags, *extra, "-I", str(PROTOCOL), "-o", str(binary), source], check=True)
    return binary


class Daemon:
    """The daemon with the fake HAL (each write sleeps 10 ms: real time for 48 kHz stereo 1920-byte buffers)."""
    def __init__(self, binary, directory, extra=None):
        self.directory = Path(directory)
        self.socket = self.directory / "audio.sock"
        self.hal = self.directory / "hal"
        self.standby = self.directory / "standby"
        self.env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.socket), FLIP_DEVICE_DIR=str(self.directory / "state"),
                        FLIP_AUDIO_TEST_STANDBY=str(self.standby), FLIP_AUDIO_QUIET=str(self.directory / "quiet"),
                        FLIP_AUDIO_TEST_HAL=str(self.hal), FLIP_AUDIO_TEST_SILENCED=str(self.directory / "silenced"),
                        FLIP_AUDIO_VOLUME_CONFIG=str(self.directory / "volume"), FLIP_AUDIO_RING_MS="400", **(extra or {}))
        self.socket.unlink(missing_ok=True)               # a killed instance leaves its socket behind
        self.process = subprocess.Popen([binary], env=self.env)
        deadline = time.monotonic() + 5
        while not self.socket.exists():
            if self.process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("daemon did not start")
            time.sleep(.01)

    def close(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        return self.process.returncode

    def connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(str(self.socket))
        return s

    def request(self, command):
        with self.connect() as s:
            send(s, command)
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while part := s.recv(4096):
                reply += part
            return reply

    def hal_lines(self):
        return self.hal.read_text().splitlines() if self.hal.exists() else []

    def open_streams(self):
        opened = closed = 0
        for line in self.hal_lines():
            opened += line.startswith("open_stream") and not line.endswith("failed")
            closed += line.startswith("close_stream")
        return opened - closed

    def threads(self):
        return len(os.listdir("/proc/%d/task" % self.process.pid))

    def descriptors(self):
        return len(os.listdir("/proc/%d/fd" % self.process.pid))


def read_line(s, timeout=5):
    s.settimeout(timeout)
    line = b""
    while not line.endswith(b"\n"):
        part = s.recv(1)
        if not part:
            break
        line += part
    return line


def synth(directory, name, seconds, codec_args, tags=None, frequency=440):
    """A synthetic tone with pink noise, made on the host with ffmpeg: no recorded audio anywhere."""
    path = Path(directory) / name
    metadata = []
    for key, value in (tags or {}).items():
        metadata += ["-metadata", "%s=%s" % (key, value)]
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "sine=frequency=%d:duration=%s:sample_rate=44100" % (frequency, seconds),
                    "-f", "lavfi", "-i", "anoisesrc=d=%s:c=pink:r=44100:a=0.05" % seconds,
                    "-filter_complex", "[0:a][1:a]amix=inputs=2,aformat=channel_layouts=stereo",
                    *codec_args, *metadata, str(path)], check=True)
    return path


FORMATS = {   # name: (extension, encoder arguments)
    "mp3": (".mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]),
    "aac": (".m4a", ["-c:a", "aac", "-b:a", "96k"]),
    "vorbis": (".ogg", ["-c:a", "libvorbis", "-q:a", "3"]),
    "opus": (".opus", ["-c:a", "libopus", "-b:a", "64k"]),
    "flac": (".flac", ["-c:a", "flac"]),
    "flac-in-ogg": (".oga", ["-c:a", "flac"]),
    "wav": (".wav", ["-c:a", "pcm_s16le"]),
    "alac": (".m4a", ["-c:a", "alac"]),
    "wma": (".wma", ["-c:a", "wmav2", "-b:a", "128k"]),
    "aiff": (".aiff", ["-c:a", "pcm_s24be", "-write_id3v2", "1"]),
    "wavpack": (".wv", ["-c:a", "wavpack"]),
    "tta": (".tta", ["-c:a", "tta"]),
    "ac3": (".ac3", ["-c:a", "ac3", "-b:a", "192k"]),
    "mp2": (".mp2", ["-c:a", "mp2", "-b:a", "192k"]),
    "caf": (".caf", ["-c:a", "pcm_s16le"]),
    "au": (".au", ["-c:a", "pcm_s16be"]),
}


def decoder():
    """The phone's decoder: the ARM flip-ffmpeg run by binfmt/qemu-user (MUSIC_FFMPEG overrides it, e.g. with the
    Vortex V3's arm64 one)."""
    return os.environ.get("MUSIC_FFMPEG", str(FFMPEG_ARM))


def temporary(prefix):
    return tempfile.TemporaryDirectory(prefix=prefix, dir=os.environ.get("TMPDIR"))


def cover(directory, name, side=300, colour="red", codec_args=()):
    """A synthetic picture (a flat colour with a test pattern), never a real cover."""
    path = Path(directory) / name
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=%dx%d" % (colour, side, side),
                    "-f", "lavfi", "-i", "testsrc=s=%dx%d" % (max(side // 2, 2), max(side // 2, 2)),
                    "-filter_complex", "[0][1]overlay=%d:%d" % (side // 4, side // 4), "-frames:v", "1", *codec_args, str(path)], check=True)
    return path


def with_picture(source, target, picture, tags=None, picture_tags=None):
    """`source` (MP3 or M4A) with `picture` embedded as its attached picture (ID3 APIC / MP4 covr), made by the host
    ffmpeg; Ogg Vorbis gets a METADATA_BLOCK_PICTURE comment (the Vorbis/FLAC picture block)."""
    import base64, struct
    target = Path(target)
    metadata = []
    for key, value in (tags or {}).items():
        metadata += ["-metadata", "%s=%s" % (key, value)]
    if target.suffix == ".ogg":
        data = Path(picture).read_bytes()
        mime = b"image/png" if data[:4] == b"\x89PNG" else b"image/jpeg"
        block = struct.pack(">II", 3, len(mime)) + mime + struct.pack(">I", 5) + b"Cover" + struct.pack(">IIIII", 0, 0, 24, 0, len(data)) + data
        metadata += ["-metadata", "METADATA_BLOCK_PICTURE=" + base64.b64encode(block).decode()]
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-map", "0:a", "-c:a", "copy", *metadata, str(target)], check=True)
        return target
    for key, value in (picture_tags or {}).items():
        metadata += ["-metadata:s:v", "%s=%s" % (key, value)]
    extra = ["-id3v2_version", "3"] if target.suffix == ".mp3" else []
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-i", str(picture), "-map", "0:a", "-map", "1",
                    "-c", "copy", "-disposition:v", "attached_pic", *extra, *metadata, str(target)], check=True)
    return target


def id3_apic(source_mp3, target, picture_bytes, mime=b"image/jpeg", description=b""):
    """An MP3 whose ID3v2.3 APIC frame holds exactly `picture_bytes` (to embed damaged pictures the host ffmpeg
    refuses to write). The source's own ID3v2 tag, if any, is dropped."""
    import struct
    data = Path(source_mp3).read_bytes()
    if data[:3] == b"ID3":
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        data = data[10 + size:]
    body = b"\x00" + mime + b"\x00" + b"\x03" + description + b"\x00" + picture_bytes
    frame = b"APIC" + struct.pack(">I", len(body)) + b"\x00\x00" + body
    n = len(frame)
    header = b"ID3\x03\x00\x00" + bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])
    Path(target).write_bytes(header + frame + data)
    return Path(target)


def bare_mp3(directory, name, seconds=1):
    """An MP3 with no tags at all, not even the encoder's (no Xing/LAME header): its audio stream has no metadata."""
    path = Path(directory) / name
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=%s" % seconds, "-c:a", "libmp3lame",
                    "-write_xing", "0", "-fflags", "+bitexact", "-flags:a", "+bitexact", "-id3v2_version", "0", "-write_id3v1", "0", str(path)], check=True)
    return path
