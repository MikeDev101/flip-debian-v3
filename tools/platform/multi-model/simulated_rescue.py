"""Private, loopback-only rescue transport for stage-1 host fixtures.

install(fake, env) extends the existing multi-model fake adb environment.
Every remote path is redirected to fake; only receiver PID identity reads
continue to use the real host /proc. Nothing invokes the real phone tools.
"""
from pathlib import Path
import os
import socket
import sys

REPO = Path(__file__).resolve().parents[3]


def avb_image(partition, size=64 * 1024):
    """A synthetic image whose AVB footer names PARTITION (tests/test_avb_partition.py builds it)."""
    sys.path.insert(0, str(REPO / "tests"))
    from test_avb_partition import stock_dump
    return stock_dump(partition, size)


SHELL = r'''import os, re, sys, tempfile
from pathlib import Path
root = Path(os.environ["FAKE"])
args = sys.argv[1:]
command_mode = bool(args and args[0] == "-c")
if args and args[0] == "-c":
    text = args[1]
    trailing = args[2:]
elif args and args[0] != "-s":
    text = Path(args[0]).read_text()
    trailing = args[1:]
else:
    text = sys.stdin.read()
    trailing = args[1:] if args else []
# A real rescue runs as root. The unprivileged host fixture must not try
# to read other users' environ; give cleanup an equivalent current-UID view.
if "/proc/[0-9]*/environ" in text:
    view = root / "proc-view"
    view.mkdir(exist_ok=True)
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if process.stat().st_uid != os.getuid():
                continue
            # Same-UID non-dumpable host programs are also outside this
            # unprivileged fixture's proc access (rescue has no such users).
            try:
                with (process / "environ").open("rb"):
                    pass
            except PermissionError:
                continue
            entry = view / process.name
            entry.mkdir(exist_ok=True)
            for name in ("environ", "stat"):
                link = entry / name
                if not link.is_symlink():
                    link.symlink_to(process / name)
        except FileNotFoundError:
            pass
    if os.environ.get("FAKE_PROC_READ_ERROR"):
        process = root / "run/flip-stage1/receiver.pid"
        if process.exists():
            pid = process.read_text().strip()
            entry = view / pid / "environ"
            if entry.is_symlink():
                bad = root / "unreadable-environ"
                bad.mkdir(exist_ok=True)
                entry.unlink()
                entry.symlink_to(bad)  # read returns EISDIR, even for root
                (root / "proc-read-error-injected").write_text(pid)
    text = text.replace("/proc/[0-9]*/environ", str(view / "[0-9]*/environ"))
    if trailing and trailing[0] == "--":
        trailing = trailing[1:]
# Do not rewrite paths already below the fixture root on nested invocations.
boundary = r"(?<![A-Za-z0-9_./-])"
replacements = [
    (r"/dev/block/by-name/", str(root / "dev") + "/"),
    (r"/dev/mmcblk0p41\b", str(root / "dev/super")),
    (r"/dev/mmcblk0p2\b", str(root / "dev/recovery")),
    (r"/sys/class/block(?=/|\b)", str(root / "sys/class/block")),
    (r"/proc/1/exe\b", str(root / "proc/1/exe")),
    (r"/proc/mounts\b", str(root / "proc/mounts")),
    (r"/run/flip-", str(root / "run/flip-")),
    (r"/dev/socket(?=/|\b)", str(root / "dev/socket")),
    (r"/data/local/tmp/", str(root / "tmp") + "/"),
    (r"/tmp/alive\b", str(root / "tmp/alive")),
]
for pattern, replacement in replacements:
    text = re.sub(boundary + pattern, lambda match: replacement, text)
text = text.replace("blockdev --getsize64", "stat -c %s")
text = re.sub(r"\bblockdev --flushbufs\b", "sync", text)  # a file has no buffer cache to drop
# Every remote script is kept, so a test can replay exactly what the installer sent.
fd, path = tempfile.mkstemp(prefix="remote-", suffix=".sh", dir=root / "tmp")
with os.fdopen(fd, "w") as script:
    script.write(text)
if command_mode:
    os.execv("/bin/bash", ["bash", "-c", text, *trailing])
os.execv("/bin/bash", ["bash", path, *trailing])
'''


PYTHON = r'''import os, signal, sys, tempfile, time
from pathlib import Path
real = os.environ["FAKE_REAL_PYTHON"]
if len(sys.argv) == 4 and sys.argv[1:3] == ["-I", "-"]:
    code = sys.stdin.read()
    fault = os.environ.get("FAKE_TRANSFER_FAULT", "")
    if fault.endswith("-recovery"):  # the fault applies to the second (recovery) transfer only
        fault = fault[:-len("-recovery")] if sys.argv[3] == os.environ["FLIP_BOOT_IMG"] else ""
    if fault == "console-lost":
        # The USB console drops (cable, phone reset) while the image still streams over its own connection.
        Path(os.environ["FAKE"], "console-lost").touch()
    if fault == "before":
        if os.environ.get("FAKE_PROC_READ_ERROR"):
            deadline = time.monotonic() + 3
            while not Path(os.environ["FAKE"], "run/flip-stage1/receiver.pid").exists():
                if time.monotonic() >= deadline:
                    raise SystemExit("receiver session not established")
                time.sleep(.005)
        raise SystemExit("injected sender failure")
    if fault == "interrupt":
        Path(os.environ["FAKE"], "interrupted").touch()
        os.kill(os.getppid(), signal.SIGTERM)
        raise SystemExit("injected installer interruption")
    if fault == "orphan":
        state = Path(os.environ["FAKE"], "run/flip-stage1")
        deadline = time.monotonic() + 3
        while not (state / "receiver.pid").exists():
            if time.monotonic() >= deadline:
                raise SystemExit("receiver session not established")
            time.sleep(.005)
        pid = int((state / "receiver.pid").read_text())
        owner = (state / "owner").read_text().strip()
        values = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        if ("FLIP_STAGE1_OWNER=" + owner).encode() not in values:
            raise SystemExit("refusing to kill a receiver without its owner tag")
        os.kill(pid, signal.SIGKILL)
        Path(os.environ["FAKE"], "orphaned").touch()
        raise SystemExit("injected receiver-coordinator death")
    if fault == "partial":
        old = 'while data := image.read(1 << 20):'
        if code.count(old) != 1:
            raise SystemExit("unrecognized stage-1 sender loop")
        code = code.replace(old, 'for data in [image.read(4096)]:')
    elif fault == "corrupt":
        old = 'client.sendall(data)'
        if code.count(old) != 1:
            raise SystemExit("unrecognized stage-1 sender write")
        code = code.replace(old, 'client.sendall(bytes([data[0] ^ 1]) + data[1:])')
    elif fault == "metadata-changed":
        # A writer that ignores the lock rewrites the LP metadata after the receiver passed its pre-write check.
        old = 'client.settimeout(120)'
        if code.count(old) != 1:
            raise SystemExit("unrecognized stage-1 sender handshake")
        super_path = str(Path(os.environ["FAKE"], "dev/super"))
        code = code.replace(old, "with open(" + repr(super_path) + ", 'r+b') as other:\n"
                            "        other.seek(12288); other.write(b'OTHER-WRITER')  # slot 0 primary header\n"
                            "    " + old)
    elif fault == "extra":
        old = 'client.sendall(data)'
        if code.count(old) != 1:
            raise SystemExit("unrecognized stage-1 sender write")
        code = code.replace(old, "client.sendall(data + b'X' * 4096)")
    address = '("172.16.42.1", 5555)'
    if code.count(address) != 1:
        raise SystemExit("refusing unrecognized stage-1 sender")
    code = code.replace(address, '("127.0.0.1", ' + os.environ["FAKE_RESCUE_PORT"] + ')')
    fd, path = tempfile.mkstemp(prefix="sender-", suffix=".py", dir=Path(os.environ["FAKE"]) / "tmp")
    with os.fdopen(fd, "w") as script:
        script.write(code)
    os.execv(real, [real, "-I", path, sys.argv[3]])
os.execv(real, [real, *sys.argv[1:]])
'''


NETCAT = r'''import os, socket, sys
if sys.argv[1:] != ["-l", "-p", "5555"]:
    raise SystemExit("fake nc refuses any non-fixture operation")
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", int(os.environ["FAKE_RESCUE_PORT"])))
    server.listen(1)
    server.settimeout(15)
    client, _ = server.accept()
    with client:
        client.settimeout(15)
        header = sys.stdin.buffer.read()
        if os.environ.get("FAKE_BAD_HELLO"):
            header = b"WRONG-TRANSFER\n"
        client.sendall(header)
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            view = memoryview(chunk)
            while view:
                count = os.write(1, view)
                if not count:
                    raise SystemExit("short fixture pipe write")
                view = view[count:]
'''


CONTROL = r'''import os, subprocess, sys
from pathlib import Path
root = Path(os.environ["FAKE"])
args = sys.argv[1:]
if args and args[0] == "wait":
    raise SystemExit(int(os.environ.get("FAKE_RESCUE_WAIT_FAIL", "0")))
if args == ["state"]:
    print("debian" if (root / "rebooted").exists() else os.environ.get("FAKE_RESCUE_STATE", "rescue"))
elif len(args) == 2 and args[0] == "ssh":
    if args[1] != 'cat /sys/class/block/mmcblk0/device/cid; cat /run/flip-root':
        raise SystemExit("unexpected fake ssh operation")
    print((root / "sys/class/block/mmcblk0/device/cid").read_text().strip())
    print(os.environ.get("FAKE_ARRIVED_ROOT", "legacy"))
elif len(args) == 2 and args[0] == "rescue-sh":
    if (root / "console-lost").exists():
        raise SystemExit(125)  # what the real helper returns when the reply never arrives
    if os.environ.get("FAKE_LOSE_REBOOT_ACK") and "exec reboot2 recovery" in args[1]:
        subprocess.run([str(root / "bin/sh"), "-c", args[1]], stdout=subprocess.DEVNULL)
        (root / "reboot-ack-lost").touch()
        raise SystemExit(1)  # real shared helper refuses a missing completion
    raise SystemExit(subprocess.run([str(root / "bin/sh"), "-c", args[1]]).returncode)
else:
    raise SystemExit("unexpected fake rescue control operation")
'''


REBOOT = r'''import os, sys
from pathlib import Path
if sys.argv[1:] != ["recovery"]:
    raise SystemExit("fake reboot2 refuses unexpected operation")
Path(os.environ["FAKE"], "rebooted").write_text("recovery\n")
'''


def install(fake: Path, env: dict) -> None:
    """Install the shell, rescue control and isolated TCP transport in fake."""
    fake = Path(fake).resolve()
    for directory in ("bin", "tmp", "dev/socket", "run", "proc/1",
                      "sys/class/block/mmcblk0/device", "sys/class/block/mmcblk0p41",
                      "sys/class/block/mmcblk0p2"):
        (fake / directory).mkdir(parents=True, exist_ok=True)
    (fake / "proc/mounts").write_text("rootfs / rootfs rw 0 0\n")
    exe = fake / "proc/1/exe"
    if exe.is_symlink() or exe.exists():
        exe.unlink()
    exe.symlink_to("/bin/busybox")
    (fake / "run/flip-rescue").touch()
    (fake / "sys/class/block/mmcblk0/device/cid").write_text("00112233445566778899aabbccddeeff\n")
    for number, name in ((41, "super"), (2, "recovery")):
        (fake / f"sys/class/block/mmcblk0p{number}/uevent").write_text(f"PARTNAME={name}\n")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env.update(FAKE=str(fake), FAKE_REAL_PYTHON=sys.executable,
               FAKE_RESCUE_PORT=str(port), FLIP_STAGE1_CONTROL=str(fake / "bin/control"))
    env["PATH"] = str(fake / "bin") + os.pathsep + env.get("PATH", os.defpath)
    for name, content in (("sh", SHELL), ("python3", PYTHON), ("nc", NETCAT),
                          ("control", CONTROL), ("reboot2", REBOOT)):
        target = fake / "bin" / name
        target.write_text(f"#!{sys.executable}\n" + content)
        target.chmod(0o755)
    rescue = fake / "rescue.img"
    rescue.write_bytes(avb_image("recovery"))                  # stage 1 refuses an image without recovery's footer
    env["FLIP_RESCUE_IMG"] = str(rescue)
