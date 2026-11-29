"""The phone steps shared by the host tools that rewrite a root (tools/flip-reflash.py, tools/flip-promote-golden.py):
commands over tools/flip, rebooting into a chosen root and committing that boot, partitions by name, and the built
image checked against build/out/SHA256SUMS.local.

Every boot is committed as soon as it is reached (tools/flip commit): the development watchdog (flip-deadman, enabled
by /state/devmode) reboots any root whose boot is not committed within 600 s, golden included, and a rewrite run from
golden can take longer than that (found 2026-11-25: flip-reflash.py did not commit its golden boot; its one run on the
phone took 3 minutes)."""
import hashlib
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
FLIP = ROOT / "tools/flip"
MAIN_LIMIT = 3                     # build/initramfs/init MAX_MAIN: attempts 4..6 boot golden
GOLDEN_LABEL = "flip-golden"       # tools/install-stage2.sh labels the golden root so
BRINGUP_SLOT_MIB = 436             # build/initramfs/init: the stage-1 root in the last 436 MiB of super


class Stop(Exception):
    pass


def ssh(command, data=None, timeout=120, check=True):
    done = subprocess.run([str(FLIP), "ssh", command], input=data, capture_output=True, timeout=timeout)
    if check and done.returncode:
        raise Stop(f"the phone refused: {command.split()[0]} ({done.stderr.decode(errors='replace').strip()[-200:]})")
    return done.stdout.decode(errors="replace")


def sayer(tool):
    def say(text):
        print(f"[{tool} {time.strftime('%H:%M:%S')}] {text}", flush=True)
    return say


def boot_id():
    try:
        return ssh("cat /proc/sys/kernel/random/boot_id", timeout=15).strip()
    except (Stop, subprocess.TimeoutExpired):
        return None


def commit():
    done = subprocess.run([str(FLIP), "commit"], capture_output=True, text=True, timeout=120)
    if done.returncode or "committed" not in done.stdout:
        raise Stop(f"the boot could not be committed: {(done.stdout + done.stderr).strip()[-200:]}")
    return done.stdout.strip()


def on_committed(root):
    """The phone runs ROOT and its boot is committed (root's own marker, flip-run.sh run_marker)."""
    return (ssh("cat /run/flip-root").strip() == root and
            ssh(". /usr/local/lib/flip/flip-run.sh && run_marker /run/flip-committed && echo yes; true").strip() == "yes")


def reboot_and_wait(expect_root, attempts=None):
    """Reboot (with the boot-attempt count set to ATTEMPTS first, when given), wait for the new boot, require
    EXPECT_ROOT and commit it. Returns the commit line."""
    before = boot_id()
    if attempts is not None:
        ssh(f"echo {int(attempts)} > /state/attempts && sync")
    subprocess.run([str(FLIP), "reboot"], capture_output=True, timeout=60)
    deadline = time.monotonic() + 600
    while True:
        now = boot_id()
        if now and now != before:
            break
        if time.monotonic() > deadline:
            raise Stop("the phone did not come back within 10 minutes")
        time.sleep(5)
    root = ssh("cat /run/flip-root").strip()
    if root != expect_root:
        raise Stop(f"the phone came back on the {root!r} root, not {expect_root!r}")
    return commit()


def partition(name):
    dev = ssh(f"for u in /sys/class/block/*/uevent; do grep -q '^PARTNAME={name}$' $u && "
              "echo /dev/$(basename $(dirname $u)); done; true").strip()
    if not dev.startswith("/dev/"):
        raise Stop(f"partition {name} not found")
    return dev


def check_image(image):
    sums = image.parent / "SHA256SUMS.local"
    want = next((line.split()[0] for line in sums.read_text().splitlines() if line.split()[1:] == [image.name]), None)
    digest = hashlib.sha256()
    with open(image, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if want != digest.hexdigest():
        raise Stop(f"{image} does not match {sums}")
    return want
