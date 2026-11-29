#!/usr/bin/env python3
"""Real-socket host tests for audio session ownership and stream handoff.

Builds from a `git archive HEAD` copy: the C daemon
(`build/tools/flip-audiod.c`, also an ASan build with a test-only pthread_create wrapper), the Python
clients (`flip-audio-native`, `flip-media`), the C helper (`audio_session_protocol.h`), a private
generation-owned copy of `tools/ux/music/flip-music.c`, and flip-ui with ui_controls_fixture.c twice:
natively with ASan/UBSan and for ARM under qemu-arm. Nothing in `build/` or `tools/ux/music/` is modified.

Environment overrides for must-fail / mutation checks:
  Q46_DIFF=<path>       apply this diff to the copy first
  Q46_AUDIOD=<path>     compile this flip-audiod.c instead of the patched one
  Q46_CLIENT=<path>     run this flip-audio-native instead of the patched one
  Q46_PROTOCOL=<path>   compile against this audio_session_protocol.h
  Q46_GUI_PATCH=<path>  a python file whose patch(tree) edits the private GUI sources (GUI mutations)
  Q46_LVGL_ARM=<path>   ARM liblvgl.a (default build/gui/obj/liblvgl.a)
  Q46_CACHE=<dir>       object cache (default $TMPDIR/flip-q46-cache); Q46_SKIP_GUI=1 skips GUI runs
"""
import contextlib
import ctypes
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import runpy
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DIFF = Path(os.environ["Q46_DIFF"]).resolve() if os.environ.get("Q46_DIFF") else None
CLIENT = {}   # the copy's flip-audio-native, loaded once the copy exists: its send() passes a request's file
sys.path.insert(0, str(ROOT / "tools/ux/journeys"))
import harness  # noqa: E402
PROTOCOL_H = HERE / "audio_session_protocol.h"
FFMPEG_ARM = ROOT / "build/tools/flip-ffmpeg"


def make_token(label: str) -> str:
    return hashlib.md5(label.encode("utf-8")).hexdigest()


def write_wav(path: Path, seconds: float = 2.0, rate: int = 16000, channels: int = 1) -> Path:
    frames = max(1, int(rate * seconds))
    sample = b"\x20\x01" * channels
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(sample * frames)
    return path


def read_line(sock: socket.socket, timeout: float = 5.0) -> bytes:
    sock.settimeout(timeout)
    buf = bytearray()
    while not buf.endswith(b"\n"):
        chunk = sock.recv(1)
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def status_fields(raw: bytes) -> dict:
    """The daemon's status answer as {field: value}; anything but one line of fields and OK is an error. Fields are
    compared whole: the line grew (ringback= 9ffe360, jack= 65b0bdf), and "generation=1" must not match 12."""
    lines = raw.decode().split("\n")
    if lines[1:] != ["OK", ""]:
        raise AssertionError(f"status answer {raw!r}")
    return dict(field.split("=", 1) for field in lines[0].split())


TREE_PATHS = (
    "build/tools",
    "build/gui",
    "build/input",
    "build/rootfs-overlay/usr/local/sbin/flip-audio-native",
    "build/rootfs-overlay/usr/local/sbin/flip-media",
    "build/rootfs-overlay/usr/local/lib/flip/media_parser.py",   # flip-media's parser hand-over (since 2026-11-22)
    "tools",                          # the interface includes from more of tools/ over time (clock-alarm, music, ...)
)


def patch_private_tree(work_dir: Path) -> Path:
    tree = work_dir / "tree"
    tree.mkdir(parents=True)
    archive = subprocess.run(["git", "archive", "HEAD", *TREE_PATHS], cwd=ROOT, capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
    # Never let git find an enclosing repository: the patch applies to this copy only.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(tree.parent))
    if DIFF:
        subprocess.run(["git", "apply", str(DIFF)], cwd=tree, check=True, env=env)
    (tree / "build/gui/lvgl").symlink_to(ROOT / "build/gui/lvgl")   # untracked; flipui.h includes "lvgl/lvgl.h"
    if os.environ.get("Q46_GUI_PATCH"):
        spec = importlib.util.spec_from_file_location("q46_gui_patch", os.environ["Q46_GUI_PATCH"])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.patch(tree)
    return tree


# ------------------------------------------------------------------ flip-ui fixture builds (host ASan, ARM qemu)
CHANGED_GUI = ("build/gui/platform.c", "build/gui/media.c", "build/gui/alerts.c")
GUI_WRAPS = ["-Wl,--wrap=shell_toast", "-Wl,--wrap=job_run_argv", "-Wl,--wrap=job_run_argv_progress", "-Wl,--wrap=job_cancel_user"]
HOST_SANITIZE = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-fno-sanitize-recover=undefined"]


def cache_dir() -> Path:
    path = Path(os.environ.get("Q46_CACHE") or Path(tempfile.gettempdir()) / "flip-q46-cache")
    path.mkdir(parents=True, exist_ok=True)
    return path


def compile_cached(cc: str, flags: list, source: Path, salt: str) -> Path:
    """One object per (compiler, flags, source text, headers); identical inputs reuse the cached object."""
    key = hashlib.sha256("\0".join([cc, *flags, salt]).encode() + source.read_bytes()).hexdigest()[:32]
    obj = cache_dir() / f"{key}.o"
    if not obj.exists():
        partial = obj.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        subprocess.run([cc, *flags, "-c", str(source), "-o", str(partial)], check=True)
        partial.replace(obj)
    return obj


def header_salt(tree: Path) -> str:
    digest = hashlib.sha256()
    for header in sorted(tree.rglob("*.h")):
        digest.update(str(header.relative_to(tree)).encode() + header.read_bytes())
    return digest.hexdigest()


def host_lvgl(tree: Path) -> Path:
    """LVGL itself is not instrumented (the fixture's own objects are); built once per lv_conf.h."""
    lvgl = ROOT / "build/gui/lvgl"
    sources = sorted(lvgl.glob("src/**/*.c"))
    key = hashlib.sha256((tree / "build/gui/lv_conf.h").read_bytes() + "".join(
        f"{p.relative_to(lvgl)}:{p.stat().st_size}" for p in sources).encode()).hexdigest()[:24]
    library = cache_dir() / f"liblvgl-host-{key}.a"
    if library.exists():
        return library
    flags = ["-O1", "-w", "-DLV_CONF_INCLUDE_SIMPLE", f"-I{tree / 'build/gui'}", f"-I{lvgl}"]
    with ThreadPoolExecutor(max_workers=16) as pool:
        objects = list(pool.map(lambda src: compile_cached("cc", flags, src, "lvgl"), sources))
    partial = library.with_suffix(f".{os.getpid()}.tmp")
    subprocess.run(["ar", "rcs", str(partial), *map(str, objects)], check=True)
    partial.replace(library)
    return library


def build_ui_fixture(tree: Path, out: Path, arch: str) -> Path:
    # The interface's own sources and include paths (its Makefile), less main.c: the fixture has its own main().
    cflags, sources = harness.interface_build(tree / "build/gui")
    includes = [flag for flag in cflags if flag.startswith(("-I", "-D"))]
    sources = [src for src in sources if src.name != "main.c"]
    changed = {(tree / rel).resolve() for rel in CHANGED_GUI}
    if arch == "host":
        cc, library = "cc", host_lvgl(tree)
        flags = ["-O1", "-g", *HOST_SANITIZE, "-Wall", "-Wno-unused-parameter", *includes]
    else:
        cc = "arm-linux-gnueabihf-gcc"
        library = Path(os.environ.get("Q46_LVGL_ARM") or ROOT / "build/gui/obj/liblvgl.a")
        flags = ["-O2", "-Wall", "-Wno-unused-parameter", *includes]
    salt = header_salt(tree)
    strict = ["-Wextra", "-Werror"]   # the files this diff changes build warning-free with the production flags
    with ThreadPoolExecutor(max_workers=16) as pool:
        objects = list(pool.map(
            lambda src: compile_cached(cc, flags + (strict if src in changed else []), src, salt), sources))
    fixture = compile_cached(cc, flags, HERE / "ui_controls_fixture.c", salt)
    binary = out / f"ui-controls-{arch}"
    link = [cc, *(HOST_SANITIZE if arch == "host" else ["-static"]), "-o", str(binary), str(fixture),
            *map(str, objects), str(library), str(harness.vterm_library(tree / "build/gui", out / f"vterm-{arch}", cc)),
            "-lutil", "-lm", *GUI_WRAPS]
    subprocess.run(link, check=True)
    return binary


class ReplyProxy:
    """Stands between flip-ui and the daemon for every control the GUI sends. Its mode file decides, per request:
    pass | delay MS (forwarded at once, answer held MS) | split MS (first byte, MS later the rest) |
    silent (never forwarded or answered) | reply TEXT (never forwarded; TEXT with escapes is the answer)."""
    def __init__(self, directory: Path, upstream: Path):
        self.path = directory / "proxy.sock"
        self.upstream = upstream
        self.mode_file = directory / "proxy-mode"
        self.mode_file.write_text("pass")
        self.log_file = directory / "proxy-log"
        self.log_file.write_text("")
        self.lock = threading.Lock()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.server.listen(16)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def forward(self, request: bytes) -> bytes:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as up:
            up.settimeout(5)
            up.connect(str(self.upstream))
            up.sendall(request)
            up.shutdown(socket.SHUT_WR)
            chunks = []
            while part := up.recv(4096):
                chunks.append(part)
            return b"".join(chunks)

    def handle(self, conn: socket.socket):
        with conn:
            conn.settimeout(5)
            request = b""
            try:
                while not request.endswith(b"\n") and (chunk := conn.recv(600)):
                    request += chunk
            except OSError:
                return
            mode = self.mode_file.read_text().strip() or "pass"
            with self.lock, open(self.log_file, "a") as log:
                log.write(request.decode(errors="replace").rstrip("\n") + "\n")
            try:
                if mode == "silent":            # hold the connection, unanswered, until the GUI closes it
                    watch = select.poll()
                    watch.register(conn, select.POLLHUP)
                    watch.poll(10000)
                    return
                if mode.startswith("reply "):
                    answer = mode[6:].encode().decode("unicode_escape").encode()
                else:
                    answer = self.forward(request)
                if mode.startswith("delay "):
                    time.sleep(int(mode.split()[1]) / 1000)
                if mode.startswith("split "):
                    conn.sendall(answer[:1])
                    time.sleep(int(mode.split()[1]) / 1000)
                    conn.sendall(answer[1:])
                else:
                    conn.sendall(answer)
            except OSError:
                pass

    def close(self):
        self.server.close()
        self.path.unlink(missing_ok=True)


def build_owned_music_helper(work_dir: Path, protocol_header: Path) -> Path:
    """The production Music helper (tools/ux/music/flip-music.c, which uses audio_session_protocol.h since
    5983643), built against protocol_header (Q46_PROTOCOL). The private adaptation of the older helper it replaces
    is gone with the integration."""
    header_dir = work_dir / "music-helper"
    header_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(protocol_header, header_dir / "audio_session_protocol.h")
    helper_bin = header_dir / "flip-music"
    subprocess.run(["cc", "-DFLIP_MUSIC_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(header_dir),
                    "-o", str(helper_bin), str(ROOT / "tools/ux/music/flip-music.c")], check=True)
    return helper_bin


def build_protocol_shim(work_dir: Path, protocol_header: Path) -> ctypes.CDLL:
    shim_dir = work_dir / "shim"
    shim_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(protocol_header, shim_dir / "audio_session_protocol.h")
    shim_c = shim_dir / "shim.c"
    shim_so = shim_dir / "libaudio_session.so"
    shim_c.write_text(
        '#define _GNU_SOURCE\n'
        '#include "audio_session_protocol.h"\n'
        'int c_token_new(char *out) { return audio_session_token_new(out) ? 1 : 0; }\n'
        'int c_send(const char *sock, const char *cmd, int ms) { return (int)audio_session_send(sock, cmd, ms); }\n'
        'int c_ctrl_token(const char *sock, const char *tok, const char *cmd, int ms) {\n'
        '    return (int)audio_session_control_token(sock, tok, cmd, ms);\n'
        '}\n'
        'int c_ctrl_gen(const char *sock, unsigned long long gen, const char *cmd, int ms) {\n'
        '    return (int)audio_session_control_generation(sock, gen, cmd, ms);\n'
        '}\n'
        'int c_parse_ready(const char *line, unsigned long long *gen) {\n'
        '    return audio_session_parse_ready(line, gen) ? 1 : 0;\n'
        '}\n'
        'int c_parse_session(const char *line, unsigned long long *gen) {\n'
        '    return audio_session_parse_session(line, gen) ? 1 : 0;\n'
        '}\n'
        'int c_is_refused(const char *line) { return audio_session_is_refused(line) ? 1 : 0; }\n'
    )
    subprocess.run(
        ["cc", "-O2", "-fPIC", "-shared", "-Wall", "-Wextra", "-Werror", "-I", str(shim_dir), "-o", str(shim_so), str(shim_c)],
        check=True,
    )
    lib = ctypes.CDLL(str(shim_so))
    lib.c_token_new.argtypes = [ctypes.c_char_p]
    lib.c_token_new.restype = ctypes.c_int
    lib.c_send.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    lib.c_send.restype = ctypes.c_int
    lib.c_ctrl_token.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    lib.c_ctrl_token.restype = ctypes.c_int
    lib.c_ctrl_gen.argtypes = [ctypes.c_char_p, ctypes.c_ulonglong, ctypes.c_char_p, ctypes.c_int]
    lib.c_ctrl_gen.restype = ctypes.c_int
    lib.c_parse_ready.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_ulonglong)]
    lib.c_parse_ready.restype = ctypes.c_int
    lib.c_parse_session.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_ulonglong)]
    lib.c_parse_session.restype = ctypes.c_int
    lib.c_is_refused.argtypes = [ctypes.c_char_p]
    lib.c_is_refused.restype = ctypes.c_int
    return lib


class RunningDaemon:
    def __init__(self, binary: Path, directory: Path, extra_env: dict | None = None):
        self.directory = directory
        self.socket_path = directory / "audio.sock"
        self.hal = directory / "hal.log"
        self.standby = directory / "standby.log"
        self.pcm = directory / "speaker.pcm"
        self.fail = directory / "fail.conf"
        self.quiet = directory / "quiet"
        self.silenced = directory / "silenced"
        self.volume = directory / "volume"
        self.volume.write_text("100\n")
        self.env = dict(
            os.environ,
            FLIP_AUDIO_SOCK=str(self.socket_path),
            FLIP_DEVICE_DIR=str(directory / "state"),
            FLIP_AUDIO_TEST_HAL=str(self.hal),
            FLIP_AUDIO_TEST_STANDBY=str(self.standby),
            FLIP_AUDIO_TEST_PCM=str(self.pcm),
            FLIP_AUDIO_TEST_FAIL=str(self.fail),
            FLIP_AUDIO_QUIET=str(self.quiet),
            FLIP_AUDIO_TEST_SILENCED=str(self.silenced),
            FLIP_AUDIO_VOLUME_CONFIG=str(self.volume),
            FLIP_AUDIO_RING_MS="600",
        )
        if extra_env:
            self.env.update(extra_env)
        self.process = subprocess.Popen([str(binary)], env=self.env)
        deadline = time.monotonic() + 5.0
        while not self.socket_path.exists():
            if self.process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("flip-audiod did not start")
            time.sleep(0.01)

    def close(self) -> int:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        return self.process.returncode

    def connect(self, timeout: float = 5.0) -> socket.socket:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(str(self.socket_path))
        return s

    def request(self, command: str, timeout: float = 5.0) -> bytes:
        with self.connect(timeout=timeout) as s:
            CLIENT["send"](s, command)               # the file a request names, passed as the client passes it
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while part := s.recv(4096):
                chunks.append(part)
            return b"".join(chunks)

    def hal_lines(self) -> list[str]:
        return self.hal.read_text().splitlines() if self.hal.exists() else []

    def open_streams(self) -> int:
        opened = closed = 0
        for line in self.hal_lines():
            if line.startswith("open_stream ") and not line.endswith("failed"):
                opened += 1
            elif line.startswith("close_stream "):
                closed += 1
        return opened - closed

    def ctxt_switches(self) -> int:
        total = 0
        task_dir = Path(f"/proc/{self.process.pid}/task")
        for tid_dir in task_dir.iterdir():
            try:
                text = (tid_dir / "status").read_text()
            except OSError:
                continue
            for line in text.splitlines():
                if line.startswith(("voluntary_ctxt_switches:", "nonvoluntary_ctxt_switches:")):
                    total += int(line.split()[1])
        return total


class SessionOwnershipSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_tmp = tempfile.TemporaryDirectory(prefix="q46-build-")
        cls.work = Path(cls.build_tmp.name)
        cls.tree = patch_private_tree(cls.work)

        audiod_override = os.environ.get("Q46_AUDIOD")
        if audiod_override:
            cls.audiod_src = Path(audiod_override).resolve()
            target = cls.work / "override/build/tools/flip-audiod.c"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cls.audiod_src, target)
            harness.copy_local_headers(target, cls.work / "override")    # the headers it includes, from its text
            cls.audiod_src = target
        else:
            cls.audiod_src = cls.tree / "build/tools/flip-audiod.c"

        cls.daemon_bin = cls.work / "flip-audiod"
        subprocess.run(
            [
                "cc",
                "-DFLIP_AUDIO_HOST_TEST",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pthread",
                "-o",
                str(cls.daemon_bin),
                str(cls.audiod_src),
            ],
            check=True,
        )

        client_override = os.environ.get("Q46_CLIENT")
        cls.client_bin = Path(client_override).resolve() if client_override else (
            cls.tree / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"
        )
        cls.client_bin.chmod(0o755)
        cls.media_bin = cls.tree / "build/rootfs-overlay/usr/local/sbin/flip-media"
        CLIENT.update(runpy.run_path(str(cls.client_bin)))
        cls.media_bin.chmod(0o755)

        proto_path = Path(os.environ["Q46_PROTOCOL"]).resolve() if os.environ.get("Q46_PROTOCOL") else PROTOCOL_H
        cls.proto = build_protocol_shim(cls.work, proto_path)
        cls.music_helper = build_owned_music_helper(cls.work, proto_path)

    @classmethod
    def tearDownClass(cls):
        cls.build_tmp.cleanup()

    def setUp(self):
        self.run_tmp = tempfile.TemporaryDirectory(prefix="q46-run-")
        self.dir = Path(self.run_tmp.name)
        self.daemon = RunningDaemon(self.daemon_bin, self.dir)
        self.short_wav = write_wav(self.dir / "short.wav", seconds=0.06, rate=16000)
        self.long_wav = write_wav(self.dir / "long.wav", seconds=6.0, rate=16000)
        self.alert_wav = write_wav(self.dir / "alert.wav", seconds=4.0, rate=48000)

    def tearDown(self):
        rc = self.daemon.close()
        self.run_tmp.cleanup()
        self.assertEqual(rc, 0)

    def wait_until(self, predicate, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.015)
        return bool(predicate())

    def spawn_client(self, *args: str) -> subprocess.Popen:
        env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket_path))
        return subprocess.Popen(
            [sys.executable, "-B", str(self.client_bin), *args],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def run_client(self, *args: str, timeout: float = 10.0) -> subprocess.CompletedProcess:
        env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket_path))
        return subprocess.run(
            [sys.executable, "-B", str(self.client_bin), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def c_ctrl_token(self, token: str, cmd: str, timeout_ms: int = 500) -> int:
        return self.proto.c_ctrl_token(
            str(self.daemon.socket_path).encode(),
            token.encode(),
            cmd.encode(),
            timeout_ms,
        )

    def c_ctrl_gen(self, gen: int, cmd: str, timeout_ms: int = 500) -> int:
        return self.proto.c_ctrl_gen(
            str(self.daemon.socket_path).encode(),
            gen,
            cmd.encode(),
            timeout_ms,
        )

    def test_01_daemon_builds_for_the_phone(self):
        """The daemon under test also builds as the phone's bionic library."""
        bionic_script = ROOT / "tools/build-stock-radio.sh"   # its inputs: tools/test-inputs.sh (bionic, android-rt)
        if os.environ.get("Q46_AUDIOD"):
            self.skipTest("Q46_AUDIOD names another daemon source")
        out_so = self.dir / "libflip-audiod.so"
        subprocess.run([str(bionic_script), str(self.audiod_src), str(out_so)], cwd=ROOT, check=True)
        self.assertTrue(out_so.exists() and out_so.stat().st_size > 0)

    def test_02_viewer_and_inline_session_tokens_block_stale_controls(self):
        tok_a = make_token("viewer-a")
        tok_b = make_token("inline-b")

        viewer = self.spawn_client("--session", tok_a, "playat", "0", str(self.long_wav))
        first = viewer.stdout.readline()
        second = viewer.stdout.readline()
        self.assertRegex(first, r"^SESSION [1-9][0-9]*\n$")
        self.assertRegex(second, r"^PLAYING [0-9]+\n$")
        gen_a = int(first.split()[1])

        # Owner's pause and resume succeed with acknowledgement.
        self.assertEqual(self.c_ctrl_token(tok_a, "pause\n"), 1)
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "1", "generation": str(gen_a)})
        self.assertEqual(self.run_client("--session", tok_a, "resume").returncode, 0)
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": str(gen_a)})

        # Inline voice note replaces viewer A with its own token.
        inline = self.spawn_client("--session", tok_b, "playat", "0", str(self.long_wav))
        in_sess = inline.stdout.readline()
        in_play = inline.stdout.readline()
        self.assertRegex(in_sess, r"^SESSION [1-9][0-9]*\n$")
        self.assertRegex(in_play, r"^PLAYING [0-9]+\n$")
        gen_b = int(in_sess.split()[1])
        self.assertGreater(gen_b, gen_a)

        out_a, _ = viewer.communicate(timeout=5)
        self.assertEqual(viewer.returncode, 1)
        self.assertIn("ERROR playback cancelled", out_a)

        # Every late action from viewer A (by token or by old generation) is rejected as stale.
        for cmd in ("pause\n", "resume\n", "media-stop\n", "stop\n"):
            self.assertEqual(self.c_ctrl_token(tok_a, cmd), 2, cmd)
            self.assertEqual(self.c_ctrl_gen(gen_a, cmd), 2, cmd)
        stale_cli = self.run_client("--session", tok_a, "media-stop")
        self.assertEqual((stale_cli.returncode, stale_cli.stdout), (2, "SKIPPED stale\n"))
        stale_gen_cli = self.run_client("--generation", str(gen_a), "pause")
        self.assertEqual((stale_gen_cli.returncode, stale_gen_cli.stdout), (2, "SKIPPED stale\n"))

        # Inline B is still actively playing and stops cleanly on its own token.
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": str(gen_b)})
        self.assertEqual(self.daemon.request(f"notify {self.short_wav}"), b"SKIPPED audio busy\n")
        self.assertEqual(self.c_ctrl_token(tok_b, "media-stop\n"), 1)
        inline.communicate(timeout=5)
        self.assertEqual(inline.returncode, 1)

    def test_03_old_completion_rejects_late_pause_resume_and_stop(self):
        tok_a = make_token("completed-clip")
        done = self.run_client("--session", tok_a, "playat", "0", str(self.short_wav))
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 3, lines)
        self.assertTrue(lines[0].startswith("SESSION "))
        self.assertTrue(lines[1].startswith("PLAYING "))
        self.assertEqual(lines[2], "OK")
        gen_a = int(lines[0].split()[1])

        # Natural completion immediately drops live generation to 0.
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})

        # Late scoped controls for the completed session return SKIPPED stale, never OK.
        for cmd in ("pause", "resume", "media-stop", "stop"):
            self.assertEqual(self.daemon.request(f"S:{tok_a} {cmd}"), b"SKIPPED stale\n", cmd)
            self.assertEqual(self.daemon.request(f"G:{gen_a} {cmd}"), b"SKIPPED stale\n", cmd)

        # Bare pause after completion must also refuse rather than arming paused=1 on dead state.
        self.assertEqual(self.daemon.request("pause"), b"ERROR no playback\n")
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})

    def test_04_stale_alert_stop_and_scoped_stop_preserve_replacements(self):
        tok_alert1 = make_token("alert-one")
        tok_alert2 = make_token("alert-two")
        tok_media = make_token("media-after-alert")

        alert1 = self.spawn_client("--session", tok_alert1, "alert", str(self.alert_wav))
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 1))
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} pause"), b"ERROR no playback\n")
        self.assertEqual(self.daemon.request("media-stop"), b"OK\n")
        self.assertEqual(self.daemon.open_streams(), 1)

        # Dismiss alert 1 with its scoped alert-stop.
        self.assertEqual(self.c_ctrl_token(tok_alert1, "alert-stop\n"), 1)
        alert1.communicate(timeout=5)
        self.assertEqual(alert1.returncode, 1)
        self.assertEqual(self.daemon.open_streams(), 0)

        # 1) Replacement media clip survives late alert-stop AND late scoped stop from alert 1.
        media = self.spawn_client("--session", tok_media, "playat", "0", str(self.long_wav))
        self.assertTrue(media.stdout.readline().startswith("SESSION "))
        self.assertTrue(media.stdout.readline().startswith("PLAYING "))
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} alert-stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.open_streams(), 1)
        self.assertEqual(self.c_ctrl_token(tok_media, "media-stop\n"), 1)
        media.communicate(timeout=5)

        # 2) Replacement second alert survives late alert-stop and scoped stop from alert 1, then stops on its own scoped stop.
        alert2 = self.spawn_client("--session", tok_alert2, "alert", str(self.alert_wav))
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 1))
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} alert-stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.open_streams(), 1)
        self.assertEqual(self.daemon.request(f"S:{tok_alert2} stop"), b"OK\n")
        alert2.communicate(timeout=5)
        self.assertEqual(self.daemon.open_streams(), 0)

        # 3) Incoming ring survives late alert-stop and scoped stop from alert 1.
        self.assertEqual(self.daemon.request("ring"), b"OK\n")
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} alert-stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request(f"S:{tok_alert1} stop"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request("preview"), b"SKIPPED audio busy\n")
        self.assertEqual(self.daemon.request("ring-stop"), b"OK\n")

    def test_05_genuine_alert_retains_owner_over_music_and_call_admits_speech(self):
        track = write_wav(self.dir / "song.wav", seconds=6.0, rate=48000, channels=2)
        bad_alert = self.dir / "corrupt-alert.wav"
        bad_alert.write_bytes(b"not a genuine wav header")

        # Start owned Music stream via flip-music helper (uses G:0 stream 48000 2 -> READY <gen> -> SESSION <gen>).
        music_env = dict(
            os.environ,
            FLIP_AUDIO_SOCK=str(self.daemon.socket_path),
            FLIP_FFMPEG=str(FFMPEG_ARM),
            FLIP_AUDIO_NATIVE=str(self.client_bin),
        )
        music = subprocess.Popen(
            [str(self.music_helper), "play", "0", str(track)],
            env=music_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        sess_line = music.stdout.readline()
        play_line = music.stdout.readline()
        self.assertRegex(sess_line, r"^SESSION [1-9][0-9]*\n$")
        self.assertRegex(play_line, r"^PLAYING [0-9]+\n$")
        music_gen = int(sess_line.split()[1])

        # A corrupt/non-WAV alert must NOT interrupt Music or steal PLAYBACK_ALERT ownership.
        self.assertEqual(self.daemon.request(f"alert {bad_alert}"), b"ERROR playback failed\n")
        self.assertEqual(status_fields(self.daemon.request("status")).get("generation"), str(music_gen))

        # A genuine alert WAV preempts Music and takes PLAYBACK_ALERT ownership.
        tok_alert = make_token("genuine-wea")
        alert_sock = self.daemon.connect()
        CLIENT["send"](alert_sock, f"S:{tok_alert} alert {self.alert_wav}")
        alert_sock.shutdown(socket.SHUT_WR)
        alert_sess = read_line(alert_sock)
        self.assertRegex(alert_sess, rb"^SESSION [1-9][0-9]*\n$")
        alert_gen = int(alert_sess.split()[1])
        self.assertGreater(alert_gen, music_gen)

        m_out, _ = music.communicate(timeout=5)
        self.assertEqual((music.returncode, m_out), (2, "ERROR playback cancelled\n"))

        # While the genuine alert WAV plays: new Music streams (helper, G:0, S:<tok>, bare) and resumes are refused; alert keeps owner.
        refused_music = subprocess.run(
            [str(self.music_helper), "play", "0", str(track)],
            env=music_env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        # exit 8: an alert's refusal (4 stays a call's or ring's)
        self.assertEqual((refused_music.returncode, refused_music.stdout), (8, "ERROR alert in progress\n"))
        self.assertEqual(self.daemon.request("G:0 stream 48000 2"), b"ERROR alert in progress\n")
        self.assertEqual(self.daemon.request(f"S:{make_token('next-song')} stream 48000 2"), b"ERROR alert in progress\n")
        self.assertEqual(self.daemon.request("stream 48000 2"), b"ERROR alert in progress\n")
        self.assertEqual(self.daemon.request(f"G:{music_gen} stream-resume"), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request("stream-resume"), b"ERROR no playback\n")
        self.assertEqual(self.daemon.request(f"play {self.short_wav}"), b"ERROR alert in progress\n")
        self.assertEqual(self.daemon.request(f"playat 0 {self.short_wav}"), b"ERROR alert in progress\n")
        self.assertEqual(self.daemon.request(f"record {self.dir / 'rec.wav'}"), b"ERROR alert in progress\n")
        self.assertEqual(status_fields(self.daemon.request("status")).get("generation"), str(alert_gen))

        # Answering a call while the alert plays cancels the alert and admits speech cleanly.
        self.daemon.hal.write_text("")
        t0 = time.monotonic()
        self.assertEqual(self.daemon.request("call receiver"), b"OK\n")
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(read_line(alert_sock), b"ERROR playback cancelled\n")
        alert_sock.close()
        hal = self.daemon.hal_lines()
        self.assertIn("close_stream 2", hal)
        self.assertIn("speech open 1", hal)
        self.assertLess(hal.index("close_stream 2"), hal.index("speech open 1"))
        self.assertEqual(status_fields(self.daemon.request("status")).get("call"), "1")
        self.assertEqual(status_fields(self.daemon.request("status")).get("generation"), "0")
        self.assertEqual(self.daemon.request("idle"), b"OK\n")

    def test_06_music_stream_generations_standby_before_pcm_and_final_write_error(self):
        # 1) Pause before the first PCM byte reaches HAL standby immediately.
        s1 = self.daemon.connect()
        s1.sendall(b"G:0 stream 48000 2\n")
        ready1 = read_line(s1)
        self.assertRegex(ready1, rb"^READY [1-9][0-9]*\n$")
        gen1 = int(ready1.split()[1])

        self.assertEqual(self.c_ctrl_gen(gen1, "stream-pause\n"), 1)
        self.assertTrue(self.wait_until(lambda: self.daemon.standby.exists(), timeout=1.0))
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "1", "generation": str(gen1)})
        self.assertEqual(self.c_ctrl_gen(gen1, "stream-resume\n"), 1)
        s1.sendall(b"\x01\x00\x02\x00" * 480)
        self.assertRegex(read_line(s1), rb"^PLAYING [0-9]+\n$")

        # 2) Stream B starts with --session token; repeating A's Stop/Pause/Resume leaves B intact.
        tok_b = make_token("music-track-b")
        s2 = self.daemon.connect()
        s2.sendall(f"S:{tok_b} stream 48000 2\n".encode())
        ready2 = read_line(s2)
        self.assertRegex(ready2, rb"^READY [1-9][0-9]*\n$")
        gen2 = int(ready2.split()[1])
        self.assertGreater(gen2, gen1)
        self.assertEqual(read_line(s1), b"ERROR playback cancelled\n")
        s1.close()

        for stale_cmd in ("stream-stop\n", "stop\n", "stream-pause\n", "stream-resume\n"):
            self.assertEqual(self.c_ctrl_gen(gen1, stale_cmd), 2, stale_cmd)
        self.daemon.pcm.unlink(missing_ok=True)
        payload = b"\x11\x22\x33\x44" * 960
        s2.sendall(payload)
        s2.shutdown(socket.SHUT_WR)
        rest = b""
        while chunk := s2.recv(4096):
            rest += chunk
        s2.close()
        self.assertRegex(rest, rb"^PLAYING [0-9]+\nOK\n$")
        self.assertEqual(self.daemon.pcm.read_bytes(), payload)

        # 3) Final four-byte HAL write failure returns ERROR playback failed, never OK.
        s3 = self.daemon.connect()
        s3.sendall(b"G:0 stream 48000 2\n")
        self.assertRegex(read_line(s3), rb"^READY [1-9][0-9]*\n$")
        self.daemon.fail.write_text("write_stream\n")
        s3.sendall(b"\x01\x02\x03\x04")
        s3.shutdown(socket.SHUT_WR)
        final_reply = b""
        while chunk := s3.recv(4096):
            final_reply += chunk
        s3.close()
        self.daemon.fail.unlink(missing_ok=True)
        self.assertEqual(final_reply, b"ERROR playback failed\n")

    def test_07_single_monotonic_pause_timeout_and_client_socket_deadlines(self):
        # Verify production source uses 70000 ms on CLOCK_MONOTONIC (never CLOCK_REALTIME).
        daemon_text = (self.tree / "build/tools/flip-audiod.c").read_text()
        self.assertNotIn("CLOCK_REALTIME", daemon_text)
        self.assertIn("CLOCK_MONOTONIC", daemon_text)
        self.assertIn("return 70000;", daemon_text)

        # Verify flip-audio-native socket timeouts: 3675s for play/playat, 70s for short controls; a recording waits in
        # short steps (it looks for the GUI's stop marker between them) under a 135 s bound.
        loader = importlib.machinery.SourceFileLoader("flip_audio_native_q46", str(self.client_bin))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
        seen_timeouts = {}
        for subcmd, extra in (("status", ()), ("record", (str(self.dir / "r.wav"),)), ("play", (str(self.short_wav),)), ("playat", ("0", str(self.short_wav)))):
            recorded = []

            class FakeSock:
                def __enter__(self_s): return self_s
                def __exit__(self_s, *a): pass
                def settimeout(self_s, val): recorded.append(val)
                def sendall(self_s, data): pass
                def sendmsg(self_s, buffers, ancillary=(), *a): return sum(len(b) for b in buffers)   # a passed file
                def shutdown(self_s, how): pass
                def recv(self_s, n):
                    if not getattr(self_s, "done", False):
                        self_s.done = True
                        return b"OK\n"
                    return b""

            orig_ensure, orig_argv = mod.ensure, sys.argv
            mod.ensure = lambda: FakeSock()
            sys.argv = ["flip-audio-native", subcmd, *extra]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = mod.main()
            finally:
                mod.ensure = orig_ensure
                sys.argv = orig_argv
            self.assertEqual(rc, 0)
            seen_timeouts[subcmd] = recorded[-1] if recorded else 70
        self.assertEqual(seen_timeouts["status"], 70)
        self.assertEqual(seen_timeouts["record"], mod.RECORD_STEP_S)
        self.assertEqual(mod.RECORD_BOUND_S, 135)
        self.assertEqual(seen_timeouts["play"], 3675)
        self.assertEqual(seen_timeouts["playat"], 3675)

        # Start a dedicated daemon with a 300 ms pause limit; prove re-pausing at 180 ms does NOT extend the deadline.
        fast_dir = self.dir / "fast-pause"
        fast_dir.mkdir()
        fast = RunningDaemon(self.daemon_bin, fast_dir, {"FLIP_AUDIO_PAUSE_MS": "300"})
        try:
            tok = make_token("pause-once")
            s = fast.connect()
            CLIENT["send"](s, f"S:{tok} playat 0 {self.long_wav}")
            s.shutdown(socket.SHUT_WR)
            self.assertTrue(read_line(s).startswith(b"SESSION "))
            self.assertTrue(read_line(s).startswith(b"PLAYING "))

            paused_at = time.monotonic()
            self.assertEqual(fast.request(f"S:{tok} pause"), b"OK\n")
            time.sleep(0.18)
            # Duplicate pause and a stale wake must NOT push the 300 ms deadline out to 480 ms.
            self.assertEqual(fast.request(f"S:{tok} pause"), b"OK\n")
            self.assertEqual(fast.request(f"S:{make_token('other')} pause"), b"SKIPPED stale\n")

            end_line = read_line(s, timeout=2.0)
            elapsed = time.monotonic() - paused_at
            s.close()
            self.assertEqual(end_line, b"ERROR pause timeout\n")
            self.assertGreaterEqual(elapsed, 0.25)
            self.assertLess(elapsed, 0.44, f"pause deadline restarted on wake/re-pause: {elapsed:.3f}s")
            self.assertEqual(fast.open_streams(), 0)
            self.assertEqual({k: status_fields(fast.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})
        finally:
            self.assertEqual(fast.close(), 0)

    def test_08_paused_and_active_disconnect_release_hal_without_idle_polling(self):
        # 1) Paused playat (with SHUT_WR, exactly like flip-audio-native): 0 context switches while idle, immediate release on close.
        tok = make_token("paused-disconnect")
        s = self.daemon.connect()
        CLIENT["send"](s, f"S:{tok} playat 0 {self.long_wav}")
        s.shutdown(socket.SHUT_WR)
        self.assertTrue(read_line(s).startswith(b"SESSION "))
        self.assertTrue(read_line(s).startswith(b"PLAYING "))
        self.assertEqual(self.c_ctrl_token(tok, "pause\n"), 1)
        self.assertTrue(self.wait_until(lambda: self.daemon.standby.exists(), timeout=1.0))
        time.sleep(0.05)  # let worker enter blocking poll()

        switches_before = self.daemon.ctxt_switches()
        time.sleep(0.25)
        switches_after = self.daemon.ctxt_switches()
        self.assertEqual(switches_after - switches_before, 0, "daemon polled while paused and idle")

        closed_at = time.monotonic()
        s.close()
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 0, timeout=0.5))
        self.assertLess(time.monotonic() - closed_at, 0.4)
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})

        # 2) Paused Music stream peer close also releases HAL output immediately without waiting 70 s.
        sm = self.daemon.connect()
        sm.sendall(b"G:0 stream 48000 2\n")
        ready = read_line(sm)
        gen_m = int(ready.split()[1])
        self.assertEqual(self.c_ctrl_gen(gen_m, "stream-pause\n"), 1)
        time.sleep(0.05)
        sm.close()
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 0, timeout=0.5))
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})

        # 3) Active client killed mid-playback releases HAL stream immediately instead of playing 6 s WAV to the end.
        tok_live = make_token("killed-client")
        proc = self.spawn_client("--session", tok_live, "playat", "0", str(self.long_wav))
        self.assertTrue(proc.stdout.readline().startswith("SESSION "))
        self.assertTrue(proc.stdout.readline().startswith("PLAYING "))
        proc.kill()
        proc.communicate(timeout=5)
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 0, timeout=0.5))

    def test_09_recorder_and_ring_lifecycle_and_guard_speech(self):
        # 1) Recorder scoped session: media-stop and stale record-stop never cut recording; matching record-stop saves valid WAV.
        rec_tok = make_token("recorder-one")
        raw_wav = self.dir / "captured.wav"
        rec = self.spawn_client("--session", rec_tok, "record", str(raw_wav))
        sess = rec.stdout.readline()
        started = rec.stdout.readline()
        self.assertRegex(sess, r"^SESSION [1-9][0-9]*\n$")
        self.assertRegex(started, r"^RECORDING [0-9]+\n$")

        for unrelated in ("media-stop", "alert-stop", "stream-stop", "ring-stop", f"S:{make_token('stale')} record-stop", f"S:{make_token('stale')} stop"):
            self.assertIn(self.daemon.request(unrelated), (b"OK\n", b"SKIPPED stale\n"))
            self.assertEqual(status_fields(self.daemon.request("status")).get("recording"), "1")

        self.assertEqual(self.c_ctrl_token(rec_tok, "record-stop\n"), 1)
        out, _ = rec.communicate(timeout=5)
        self.assertEqual(rec.returncode, 0, out)
        with wave.open(str(raw_wav), "rb") as wf:
            self.assertGreater(wf.getnframes(), 0)
        self.assertEqual(raw_wav.stat().st_mode & 0o777, 0o600)

        # 2) flip-media record --session <tok> end-to-end with patched flip-audio-native.
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        shutil.copy2(self.client_bin, bin_dir / "flip-audio-native")
        (bin_dir / "flip-audio-native").chmod(0o755)
        fake_ffmpeg = bin_dir / "fake-ffmpeg"
        # the media parser's interface (media_parser.py): the output is the descriptor after the second -fd
        fake_ffmpeg.write_text('#!/bin/sh\nn=0; prev=\nfor a; do [ "$prev" = -fd ] && n=$((n+1)) && [ $n = 2 ] && out=$a; prev=$a; done\n'
                               'printf "ftypM4A " >&"$out"\n')
        fake_ffmpeg.chmod(0o755)
        media_root = self.dir / "media-root"
        (media_root / "Recordings").mkdir(parents=True)
        rec_tok2 = make_token("recorder-two")
        dest_m4a = media_root / "Recordings/Voice note 2026-11-17 12.00.00.m4a"
        media_env = dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
            FLIP_AUDIO_SOCK=str(self.daemon.socket_path),
            FLIP_MEDIA_ROOT=str(media_root),
            FLIP_MEDIA_CACHE=str(self.dir / "media-cache"),
            FLIP_FFMPEG=str(fake_ffmpeg),
        )
        mproc = subprocess.Popen(
            [sys.executable, "-B", str(self.media_bin), "record", "--session", rec_tok2, str(dest_m4a)],
            env=media_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        line = mproc.stdout.readline()
        self.assertRegex(line, r"^STARTED [0-9]+\n$")
        time.sleep(0.06)
        self.assertEqual(self.c_ctrl_token(rec_tok2, "record-stop\n"), 1)
        mout, merr = mproc.communicate(timeout=10)
        self.assertEqual(mproc.returncode, 0, merr)
        self.assertIn("\taudio/mp4\t", mout)
        self.assertTrue(dest_m4a.exists() and dest_m4a.stat().st_size > 0)
        # an encoder that exits 0 but writes nothing: no voice note is published (an empty file was, 2026-11-23)
        silent = bin_dir / "silent-ffmpeg"; silent.write_text("#!/bin/sh\nexit 0\n"); silent.chmod(0o755)
        empty_m4a = media_root / "Recordings/Voice note 2026-11-17 12.00.01.m4a"
        rec_tok3 = make_token("recorder-three")
        eproc = subprocess.Popen([sys.executable, "-B", str(self.media_bin), "record", "--session", rec_tok3, str(empty_m4a)],
                                 env=dict(media_env, FLIP_FFMPEG=str(silent)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertRegex(eproc.stdout.readline(), r"^STARTED [0-9]+\n$")
        time.sleep(0.06)
        self.assertEqual(self.c_ctrl_token(rec_tok3, "record-stop\n"), 1)
        eout, _ = eproc.communicate(timeout=10)
        self.assertNotEqual(eproc.returncode, 0)
        self.assertNotIn("audio/mp4", eout)
        self.assertFalse(empty_m4a.exists())

        # 3) Guard speech: call entry joins worker and closes media PCM BEFORE speech opens; scoped starts fail in call.
        self.daemon.hal.write_text("")
        tok_play = make_token("speech-guard")
        p = self.spawn_client("--session", tok_play, "playat", "0", str(self.long_wav))
        self.assertTrue(p.stdout.readline().startswith("SESSION "))
        self.assertTrue(p.stdout.readline().startswith("PLAYING "))
        self.assertEqual(self.daemon.request("call receiver"), b"OK\n")
        p.communicate(timeout=5)
        hal = self.daemon.hal_lines()
        self.assertLess(hal.index("close_stream 2"), hal.index("set_mode 2"))
        self.assertLess(hal.index("set_mode 2"), hal.index("speech open 1"))
        self.assertEqual(self.daemon.request(f"S:{make_token('late')} playat 0 {self.short_wav}"), b"ERROR call in progress\n")
        self.assertEqual(self.daemon.request("idle"), b"OK\n")

    def test_10_acknowledgement_guards_and_arm_viewer_pause_truthfulness(self):
        # Empty/invalid tokens and generation 0 must NEVER degrade to global unscoped commands.
        s = self.daemon.connect()
        CLIENT["send"](s, f"play {self.long_wav}")
        s.shutdown(socket.SHUT_WR)
        self.assertTrue(self.wait_until(lambda: self.daemon.open_streams() == 1))

        for bad_tok in ("", "short", "A" * 32, "g" * 32):
            self.assertEqual(self.c_ctrl_token(bad_tok, "media-stop\n"), 2)
            self.assertEqual(self.c_ctrl_token(bad_tok, "pause\n"), 2)
        self.assertEqual(self.c_ctrl_gen(0, "media-stop\n"), 2)
        self.assertEqual(self.c_ctrl_gen(0, "pause\n"), 2)
        self.assertEqual(self.daemon.open_streams(), 1, "invalid token/gen degraded to unscoped stop!")
        self.assertEqual(status_fields(self.daemon.request("status")).get("paused"), "0")

        # Unreachable socket returns AUDIO_CONTROL_ERR (0).
        dead_sock = str(self.dir / "missing.sock").encode()
        self.assertEqual(self.proto.c_ctrl_token(dead_sock, make_token("x").encode(), b"pause\n", 100), 0)
        self.assertEqual(self.daemon.request("stop"), b"OK\n")
        s.close()

        # The released GUI checks, now through the shared fixture, natively (ASan/UBSan) and as the ARM build.
        for arch in self.gui_arches():
            self.run_ui_fixture(arch, "viewer")
        self.assertEqual({k: status_fields(self.daemon.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": "0"})

    # --------------------------------------------------------------------------- GUI fixture plumbing
    def gui_arches(self) -> list:
        if os.environ.get("Q46_SKIP_GUI"):
            return []
        arches = ["host"]
        lvgl_arm = Path(os.environ.get("Q46_LVGL_ARM") or ROOT / "build/gui/obj/liblvgl.a")
        if lvgl_arm.exists() and shutil.which("arm-linux-gnueabihf-gcc") and shutil.which("qemu-arm"):
            arches.append("arm")
        return arches

    def run_ui_fixture(self, arch: str, scenario: str) -> dict:
        sys.path.insert(0, str(ROOT / "tools/ux/journeys"))
        import harness

        out = self.dir / f"ui-{arch}-{scenario}"
        out.mkdir()
        binary = build_ui_fixture(self.tree, out, arch)
        work = out / "work"
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True)
        shutil.copy2(self.alert_wav, out / "default_tone.wav")
        proxy = ReplyProxy(out, self.daemon.socket_path)
        env = dict(
            os.environ,
            FLIPUI_FAKEFB=str(work / "fb0"),
            FLIPUI_FAKEFB1=str(work / "fb1"),
            FLIPUI_MOCK=str(work / "mock"),
            FLIP_CONTACTS=str(work / "contacts"),
            FLIP_FILE_ROOT=str(work / "files"),
            FLIP_FILE_MOUNTS=str(work / "mounts"),
            FLIPUI_EVENTS=str(work / "events"),
            FLIP_T9_DICT=str(ROOT / "build/rootfs-overlay/usr/share/flip/t9-en.tsv"),
            FLIP_AUDIO_SOCK=str(proxy.path),
            Q46_REAL_SOCK=str(self.daemon.socket_path),
            Q46_PROXY_MODE=str(proxy.mode_file),
            Q46_PROXY_LOG=str(proxy.log_file),
            FLIP_ALERT_TONES=str(out),
            Q46_CLIENT_BIN=str(self.client_bin),
            Q46_WAV=str(write_wav(out / "voice-note.wav", seconds=600.0, rate=8000)),   # the fake HAL plays 12x fast
            ASAN_OPTIONS="detect_leaks=0:abort_on_error=0",
            UBSAN_OPTIONS="print_stacktrace=1:halt_on_error=1",
        )
        command = [str(binary), scenario] if arch == "host" else ["qemu-arm", str(binary), scenario]
        started = time.monotonic()
        try:
            with harness.host_slot():
                done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
        finally:
            proxy.close()
        self.assertEqual(done.returncode, 0, f"{arch} {scenario}\nstdout={done.stdout}\nstderr={done.stderr[-4000:]}")
        latency = {}
        for line in done.stdout.splitlines():
            if line.startswith("LATENCY "):
                _, name, value = line.split()
                latency[name] = int(value)
        report = {"arch": arch, "scenario": scenario, "seconds": round(time.monotonic() - started, 2),
                  "requests": len(proxy.log_file.read_text().splitlines()), "latency_us": latency}
        print("UI-FIXTURE " + json.dumps(report), file=sys.stderr)
        return report

    def daemon_on(self, directory: Path, extra_env: dict | None = None, binary: Path | None = None) -> RunningDaemon:
        directory.mkdir(exist_ok=True)
        return RunningDaemon(binary or self.daemon_bin, directory, extra_env)

    def client_on(self, socket_path: Path, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, FLIP_AUDIO_SOCK=str(socket_path))
        return subprocess.run([sys.executable, "-B", str(self.client_bin), *args], env=env,
                              capture_output=True, text=True, timeout=10)

    def test_11_admission_survives_a_worker_that_finishes_before_the_parent_resumes(self):
        """A test-only pthread_create wrapper runs each new worker to completion (it replies and frees its record)
        before the daemon's admission code continues; the ASan build reports any read of that record."""
        shim = self.dir / "finish-first.c"
        shim.write_text(
            "#define _GNU_SOURCE\n#include <pthread.h>\n#include <stdlib.h>\n#include <unistd.h>\n"
            "int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);\n"
            "struct run { void *(*start)(void *); void *arg; int done[2]; };\n"
            "static void *finish_first(void *argument) {\n"
            "    struct run *run = argument; void *result = run->start(run->arg); char byte = 1;\n"
            "    while (write(run->done[1], &byte, 1) != 1) {}\n"
            "    return result;\n}\n"
            "int __wrap_pthread_create(pthread_t *thread, const pthread_attr_t *attr, void *(*start)(void *), void *arg) {\n"
            "    const char *flag = getenv(\"Q46_SYNC_WORKER\");\n"
            "    if (!flag || access(flag, F_OK)) return __real_pthread_create(thread, attr, start, arg);\n"
            "    struct run *run = malloc(sizeof *run); char byte;\n"
            "    if (!run || pipe(run->done)) abort();\n"
            "    run->start = start; run->arg = arg;\n"
            "    int rc = __real_pthread_create(thread, attr, finish_first, run);\n"
            "    if (!rc) while (read(run->done[0], &byte, 1) != 1) {}\n"
            "    close(run->done[0]); close(run->done[1]); free(run);\n"
            "    return rc;\n}\n"
        )
        asan_bin = self.dir / "flip-audiod-asan"
        # -O0: at -O1 GCC drops the check of a load it already checked before pthread_create (observed for the
        # playback path), which would hide exactly this read.
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-O0", "-g", "-fsanitize=address", "-fno-omit-frame-pointer",
                        "-Wall", "-Wextra", "-Werror", "-pthread", "-Wl,--wrap=pthread_create", "-o", str(asan_bin),
                        str(self.audiod_src), str(shim)], check=True)
        flag = self.dir / "sync-worker"
        reports = self.dir / "asan-report"
        d = self.daemon_on(self.dir / "asan-daemon", {
            "Q46_SYNC_WORKER": str(flag),
            "ASAN_OPTIONS": f"detect_leaks=0:halt_on_error=1:log_path={reports}",
        }, binary=asan_bin)
        try:
            def admitted_then_finished(command: str, expected: str) -> bytes:
                reply = d.request(command)
                self.assertRegex(reply.decode(), expected, command)
                self.assertEqual(list(self.dir.glob("asan-report*")), [], (command, [p.read_text()[:700] for p in self.dir.glob("asan-report*")]))
                self.assertIsNone(d.process.poll(), f"daemon died after {command!r}")
                self.assertEqual(status_fields(d.request("status")).get("generation"), "0")
                generation = re.search(rb"(?:SESSION|READY) ([0-9]+)", reply)
                if generation:
                    self.assertEqual(d.request(f"G:{generation.group(1).decode()} stop"), b"SKIPPED stale\n")
                return reply

            flag.touch()
            # Short seek past EOF: SESSION and OK before the parent records the session.
            admitted_then_finished(f"S:{make_token('eof')} playat 3600000 {self.short_wav}", r"^SESSION [1-9][0-9]*\nOK\n$")
            admitted_then_finished(f"G:0 playat 3600000 {self.short_wav}", r"^SESSION [1-9][0-9]*\nOK\n$")
            # A clip that plays out completely before the parent resumes.
            admitted_then_finished(f"S:{make_token('whole')} playat 0 {self.short_wav}",
                                   r"^SESSION [1-9][0-9]*\nPLAYING [0-9]+\nOK\n$")
            # Real HAL errors: the output stream does not open.
            d.fail.write_text("open_stream\n")
            admitted_then_finished(f"S:{make_token('hal')} playat 0 {self.long_wav}", r"^ERROR playback failed\n$")
            admitted_then_finished(f"S:{make_token('alert-hal')} alert {self.alert_wav}", r"^ERROR playback failed\n$")
            admitted_then_finished("G:0 stream 48000 2", r"^ERROR playback failed\n$")
            # Recorder open failures: the HAL input, an existing destination, a stop requested before it opened.
            d.fail.write_text("input_open\n")
            admitted_then_finished(f"S:{make_token('rec-hal')} record {self.dir / 'rec-hal.wav'}", r"^ERROR recording failed\n$")
            d.fail.unlink()
            taken = self.dir / "taken.wav"
            taken.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):           # the client makes the file: never over an existing one
                d.request(f"S:{make_token('rec-taken')} record {taken}")
            self.assertEqual(taken.read_bytes(), b"existing")
            # a record request that passes no file (the daemon opens none; the stop marker is the client's, tested in
            # tests/test_audiod.py Client): refused, and the daemon is unharmed
            with d.connect() as s:
                s.sendall(f"G:0 record {self.dir / 'unpassed.wav'}\n".encode()); s.shutdown(socket.SHUT_WR)
                self.assertEqual(s.recv(4096), b"ERROR recording failed\n")
            self.assertIsNone(d.process.poll())
            self.assertFalse((self.dir / "unpassed.wav").exists())
            flag.unlink()
            # Afterwards the daemon still admits and controls a live session by the generation it reported.
            s = d.connect()
            CLIENT["send"](s, f"S:{make_token('after')} playat 0 {self.long_wav}")
            s.shutdown(socket.SHUT_WR)
            live = int(read_line(s).split()[1])
            self.assertTrue(read_line(s).startswith(b"PLAYING "))
            self.assertEqual({k: status_fields(d.request("status")).get(k) for k in ("paused", "generation")}, {"paused": "0", "generation": str(live)})
            self.assertEqual(d.request(f"G:{live} media-stop"), b"OK\n")
            self.assertEqual(read_line(s), b"ERROR playback cancelled\n")
            s.close()
        finally:
            self.assertEqual(d.close(), 0)
        self.assertEqual(list(self.dir.glob("asan-report*")), [])

    def test_12_generations_from_a_dead_daemon_never_reach_its_replacement(self):
        """Every public generation caller (raw socket, flip-audio-native --generation, the C helper) sends a
        generation it kept from a daemon that has since died; the restarted daemon's first session of each kind
        (playing, ringing, recording, Music stream) must stay untouched."""
        def playat(d, token):
            s = d.connect()
            CLIENT["send"](s, f"S:{token} playat 0 {self.long_wav}")
            s.shutdown(socket.SHUT_WR)
            generation = int(read_line(s).split()[1])
            self.assertTrue(read_line(s).startswith(b"PLAYING "))
            return generation, s

        def ring(d, token):
            reply = d.request(f"S:{token} ring")
            self.assertRegex(reply.decode(), r"^SESSION [1-9][0-9]*\nOK\n$")
            return int(reply.split()[1]), None

        def record(d, token):
            s = d.connect()
            CLIENT["send"](s, f"S:{token} record {d.directory / (token + '.wav')}")
            s.shutdown(socket.SHUT_WR)
            generation = int(read_line(s).split()[1])
            self.assertTrue(read_line(s).startswith(b"RECORDING "))
            return generation, s

        def stream(d, token):
            s = d.connect()
            s.sendall(f"S:{token} stream 48000 2\n".encode())
            ready = read_line(s)
            self.assertRegex(ready.decode(), r"^READY [1-9][0-9]*\n$")
            return int(ready.split()[1]), s

        kinds = (
            ("playing", playat, ("pause", "resume", "media-stop", "stop"), b"paused=0"),
            ("ringing", ring, ("ring-stop", "stop"), b"paused=0"),
            ("recording", record, ("record-stop", "stop"), b"recording=1"),
            ("stream", stream, ("stream-pause", "stream-resume", "stream-stop", "stop"), b"paused=0"),
        )
        for name, start, controls, live_mark in kinds:
            with self.subTest(kind=name):
                place = self.dir / f"restart-{name}"
                env = {"FLIP_AUDIO_RING_MS": "20000"}
                first = self.daemon_on(place, env)
                old_token = make_token(f"{name}-dead")
                old_generation, old_sock = start(first, old_token)
                first.process.kill()
                first.process.wait()
                first.socket_path.unlink()            # what the next instance does itself; lets the fixture wait for it
                if old_sock:
                    old_sock.close()
                second = self.daemon_on(place, env)
                try:
                    generation, sock = start(second, make_token(f"{name}-new"))
                    for control in controls:
                        self.assertEqual(second.request(f"G:{old_generation} {control}"), b"SKIPPED stale\n", control)
                        self.assertEqual(self.proto.c_ctrl_gen(str(second.socket_path).encode(), old_generation,
                                                               f"{control}\n".encode(), 500), 2, control)
                        cli = self.client_on(second.socket_path, "--generation", str(old_generation), control)
                        self.assertEqual((cli.returncode, cli.stdout), (2, "SKIPPED stale\n"), control)
                        self.assertEqual(second.request(f"S:{old_token} {control}"), b"SKIPPED stale\n", control)
                        status = second.request("status")
                        self.assertEqual(status_fields(status).get("generation"), str(generation), control)
                        self.assertIn(live_mark, status, control)
                    self.assertGreater(generation, old_generation)
                    stop = {"playing": "media-stop", "ringing": "ring-stop", "recording": "record-stop", "stream": "stream-stop"}[name]
                    self.assertEqual(second.request(f"G:{generation} {stop}"), b"OK\n")
                    if sock:
                        sock.close()
                finally:
                    self.assertEqual(second.close(), 0)

    def test_13_gui_controls_never_wait_and_follow_only_acknowledged_replies(self):
        arches = self.gui_arches()
        if not arches:
            self.skipTest("Q46_SKIP_GUI")
        for arch in arches:
            report = self.run_ui_fixture(arch, "async")
            latency = report["latency_us"]
            for name in ("key_pause_500ms_ack", "key_repeat_while_pending", "loop_pass_worst_while_pending",
                         "key_pause_silent_daemon", "loop_pass_worst_while_silent", "ring_stop_silent_daemon",
                         "key_alert_dismiss_500ms_ack"):
                self.assertLess(latency[name], 50000, (arch, name, latency))
            self.assertLess(latency["key_pause_500ms_ack"] - latency["key_pause_immediate_ack"], 50000, (arch, latency))
        self.assertEqual(status_fields(self.daemon.request("status")).get("generation"), "0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
