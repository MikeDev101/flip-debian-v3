#!/usr/bin/env python3
"""Promote the golden root: write build/out/rootfs-1g.ext4 to the golden root (offset 0 of `super`, as stage 2 does)
from a committed main boot that already runs that build, boot golden once on purpose, and come back to main.
Design and its first run by hand: docs/platform/golden-promotion.md.

  tools/flip-promote-golden.py [--image build/out/rootfs-1g.ext4] [--backup-dir DIR]

Steps, each checked before the next; on a failure it stops and says where the phone is:
  1. the phone runs main and its boot is committed; the image matches build/out/SHA256SUMS.local, was built from
     HEAD (its ext4 UUID, as build/make-images.sh derives it from the commit) and ends before the
     stage-1 root in the last 436 MiB of super; the drift audit finds main equal to the build (files, packages; a
     boot or recovery partition that differs is reported, not refused: golden is neither)
  2. the current golden (the image's length of super) is saved to the host (DIR, default ~/.local/share/flip-backup,
     mode 0600) and its hash compared with the phone's
  3. the image is written to super from offset 0 (tools/flip flash: read back and compared), checked (e2fsck), labelled
     flip-golden, checked again read-only
  4. reboot into golden (the attempt count set to main's limit), check root=golden, commit; wait for the first usable
     screen and, when the radio starts at boot, LTE+IMS; report both
  5. reboot into main (attempt count 0), check root=main, commit
A new golden's first boot is a new install's first boot: step 4 is where its defects show (three did, 2026-11-24/25).
The saved golden holds no person's data, but it is kept private like every backup.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/install"))
from phone_steps import (BRINGUP_SLOT_MIB, FLIP, GOLDEN_LABEL, MAIN_LIMIT, Stop, check_image, on_committed,  # noqa: E402
                         partition, reboot_and_wait, sayer, ssh)

say = sayer("flip-promote-golden")
DRIFT = ROOT / "tools/acceptance/phone-drift/drift.py"
FILE_DRIFT = ("differs", "mode", "link", "missing", "unknown", "modified", "bytecode", "package-missing", "package-extra")


def fits(image_bytes, super_sectors):
    """The image ends before the stage-1 root (tools/install-stage2.sh's rule)."""
    return (image_bytes + (1 << 20) - 1) >> 20 <= super_sectors // 2048 - BRINGUP_SLOT_MIB


def expected_uuid(label, rev, epoch):
    """The ext4 UUID build/make-images.sh gives an image of LABEL built at commit REV (its ext4(): sha256 of
    "label:rev:epoch", laid out as a version-4 UUID). Equal UUIDs: the image was built from that commit."""
    import hashlib
    seed = hashlib.sha256(f"{label}:{rev}:{epoch}".encode()).hexdigest()
    return f"{seed[:8]}-{seed[8:12]}-4{seed[13:16]}-8{seed[17:20]}-{seed[20:32]}"


def built_from_head(image):
    """Refuses an image not built from this checkout's HEAD: a stale build would carry an older tree (2026-11-25: an
    image built before a new file was committed left it out of golden, and golden's radio then failed). The build
    takes only committed files (tools/install: git ls-files), so the commit names the content."""
    git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True).stdout.strip()
    rev, epoch = git("rev-parse", "HEAD"), git("log", "-1", "--format=%ct")
    got = subprocess.run(["blkid", "-p", "-o", "value", "-s", "UUID", str(image)], capture_output=True, text=True).stdout.strip()
    label = subprocess.run(["blkid", "-p", "-o", "value", "-s", "LABEL", str(image)], capture_output=True, text=True).stdout.strip()
    if not got or got != expected_uuid(label, rev, epoch):
        raise Stop(f"{image.name} was not built from HEAD ({rev[:8]}): build/build-all.sh first")
    return rev


def drift_refusals(result):
    """The drift audit's file and package findings (each refuses); partitions are only reported."""
    return [f"{kind} {path}" for kind in FILE_DRIFT for path, _ in result.get(kind, [])]


def main_matches_build():
    with tempfile.TemporaryDirectory(prefix="flip-promote-") as tmp:
        path = Path(tmp) / "drift.json"
        subprocess.run([sys.executable, str(DRIFT), "--json", str(path)], capture_output=True, text=True, timeout=1800)
        try:
            result = json.loads(path.read_text())
        except (OSError, ValueError):
            raise Stop("the drift audit gave no result")
    refused = drift_refusals(result)
    if refused:
        raise Stop(f"main differs from the build golden would be written from ({len(refused)}): "
                   + "; ".join(refused[:5]))
    return [f"{name} {note}" for name, note in result.get("partition", [])]


def save_golden(dev, size, backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True); os.chmod(backup_dir, 0o700)
    path = backup_dir / f"golden-{time.strftime('%Y%m%d-%H%M%S')}.img"
    digest = hashlib.sha256()
    with open(path, "wb") as out:
        os.fchmod(out.fileno(), 0o600)
        reader = subprocess.Popen([str(FLIP), "ssh", f"head -c {size} {dev}"], stdout=subprocess.PIPE)
        for block in iter(lambda: reader.stdout.read(1 << 20), b""):
            out.write(block); digest.update(block)
        if reader.wait(timeout=1800):
            raise Stop("reading the current golden failed")
    phone = ssh(f"head -c {size} {dev} | sha256sum", timeout=1800).split()[:1]
    if path.stat().st_size != size or phone != [digest.hexdigest()]:
        raise Stop(f"the saved golden {path} does not match the phone's")
    return path


def wait_ready(seconds=240):
    """(first usable screen ms, LTE+IMS ms or None when the radio does not start at boot), from this boot's stamps."""
    radio = ssh("test -e /etc/flip/autostart-modem && echo yes; true").strip() == "yes"
    want = "/run/flip-ui/home-first-frame" + (" /run/flip-radio-first-ready" if radio else "")
    deadline = time.monotonic() + seconds
    while ssh(f"for f in {want}; do test -s $f || echo missing; done; true").strip():
        if time.monotonic() > deadline:
            raise Stop(f"not ready within {seconds} s after the commit ({want})")
        time.sleep(5)
    stamps = [line.split()[1] for line in ssh(f"cat {want}").splitlines() if len(line.split()) == 2]
    return int(stamps[0]), int(stamps[1]) if radio else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", default=str(ROOT / "build/out/rootfs-1g.ext4"))
    parser.add_argument("--backup-dir", default=str(Path.home() / ".local/share/flip-backup"))
    args = parser.parse_args()
    image = Path(args.image).resolve()
    where = "main (nothing written yet)"
    try:
        # 1
        if not on_committed("main"):
            raise Stop("the phone is not on a committed main boot")
        digest = check_image(image)
        built_from_head(image)
        dev = partition("super")
        sectors = int(ssh(f"cat /sys/class/block/{dev.rsplit('/', 1)[1]}/size").strip() or 0)
        if not fits(image.stat().st_size, sectors):
            raise Stop("the image would overwrite the stage-1 root at the end of super")
        noted = main_matches_build()
        say(f"image {image.name} {digest[:12]}; main equals the build" + (f" (partitions: {'; '.join(noted)})" if noted else ""))
        # 2
        saved = save_golden(dev, image.stat().st_size, Path(args.backup_dir))
        say(f"current golden saved: {saved}")
        # 3
        where = "main; golden being written (main untouched; a failed write leaves golden unbootable until rewritten)"
        flashed = subprocess.run([str(FLIP), "flash", "super", str(image)], capture_output=True, text=True, timeout=3600)
        if "VERIFIED super" not in flashed.stdout:
            raise Stop(f"writing super failed: {flashed.stdout[-300:]}")
        checked = ssh(f"e2fsck -fy {dev} >/dev/null 2>&1; s=$?; [ $s -le 1 ] || exit $s; tune2fs -L {GOLDEN_LABEL} {dev} "
                      f">/dev/null && e2fsck -fn {dev} >/dev/null 2>&1 && blkid -s LABEL -o value {dev}", timeout=1800).strip()
        if checked != GOLDEN_LABEL:
            raise Stop(f"the written golden did not check clean ({checked!r})")
        say("golden written, read back, checked and labelled")
        # 4
        where = "rebooting into the new golden (main untouched)"
        say(f"golden booted: {reboot_and_wait('golden', attempts=MAIN_LIMIT)}")
        where = "the new golden (main untouched)"
        screen, radio = wait_ready()
        say(f"golden's first boot: first screen {screen} ms" + (f", LTE+IMS {radio} ms" if radio is not None else ""))
        # 5
        where = "rebooting into main"
        say(f"back on main: {reboot_and_wait('main', attempts=0)}")
    except (Stop, subprocess.TimeoutExpired) as error:
        print(f"flip-promote-golden: {error}; the phone is on {where}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
