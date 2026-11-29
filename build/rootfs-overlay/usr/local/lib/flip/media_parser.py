"""The media parser, flip-ffmpeg, as its own user (privileges.md: flip-parse, no groups, bounded by flip-hookd).

    code, error = run(arguments, source, target, timeout, stderr=False)

The caller opens the file to parse (SOURCE) and the file to write (TARGET) and hands over only those two
descriptors with /dev/null as standard input and output; ARGUMENTS name them `-fd 3 -i fd:` and `-fd 4 fd:`. A
crafted picture, video or sound then reaches nothing but them. CODE is the exit code (negative: the signal that
ended it), ERROR its standard error when asked for. subprocess.TimeoutExpired after TIMEOUT seconds (the parser is
ended: closing the connection ends it); OSError when it cannot be asked (flip-hookd is not running).

FLIP_FFMPEG (tests): a decoder run directly, as the caller, on the same two descriptors.
"""
import os
import selectors
import socket
import struct
import subprocess
import time

SOCKET = "/run/flip-ui-hook.sock"
INPUT, OUTPUT = "3", "4"           # the parser's descriptors, named after -fd


def _direct(decoder, arguments, source, target, timeout, stderr):
    fds = {INPUT: str(source), OUTPUT: str(target)}
    named = [fds.get(a, a) if i and arguments[i - 1] == "-fd" else a for i, a in enumerate(arguments)]
    done = subprocess.run([decoder, *named], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE if stderr else subprocess.DEVNULL, pass_fds=(source, target),
                          timeout=timeout)
    return done.returncode, done.stderr or b""


def _code(status):
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    return -os.WTERMSIG(status) if os.WIFSIGNALED(status) else 126


def run(arguments, source, target, timeout, stderr=False):
    decoder = os.environ.get("FLIP_FFMPEG")
    if decoder:
        return _direct(decoder, arguments, source, target, timeout, stderr)
    words = ["flip-ffmpeg", *arguments]
    message = b"%d\0" % len(words) + b"".join(os.fsencode(w) + b"\0" for w in words)
    null = os.open(os.devnull, os.O_RDWR | os.O_CLOEXEC)
    reader, writer = os.pipe2(os.O_CLOEXEC) if stderr else (-1, -1)
    error, status = bytearray(), None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_CLOEXEC) as connection:
            connection.connect(os.environ.get("FLIP_UI_HOOK_SOCKET", SOCKET))
            descriptors = (null, null, writer if stderr else null, source, target)
            connection.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("5i", *descriptors))])
            if stderr:
                os.close(writer); writer = -1          # only the parser holds it now: its end is the end of error
            deadline = time.monotonic() + timeout
            with selectors.DefaultSelector() as ready:
                ready.register(connection, selectors.EVENT_READ, "status")
                if stderr:
                    ready.register(reader, selectors.EVENT_READ, "error")
                while status is None or stderr and reader in ready.get_map():
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise subprocess.TimeoutExpired(words, timeout)
                    for key, _ in ready.select(left):
                        if key.data == "status":
                            answer = connection.recv(4)
                            status = struct.unpack("i", answer)[0] if len(answer) == 4 else -1
                            ready.unregister(connection)
                        else:
                            chunk = os.read(reader, 65536)
                            if chunk and len(error) < 1 << 20:
                                error += chunk
                            elif not chunk:
                                ready.unregister(reader)
    finally:
        for fd in (null, reader, writer):
            if fd >= 0:
                os.close(fd)
    if status == -1:
        raise OSError("flip-hookd refused the media parser")
    return _code(status), bytes(error)
