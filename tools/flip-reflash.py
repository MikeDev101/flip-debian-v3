#!/usr/bin/env python3
"""Reflash the phone's main root with a built image, keeping the person's data and the phone's own identity (the
`data` lines of tools/install/manifest.txt). Never writes the golden root; runs the write from it.

  tools/flip-reflash.py [--image build/out/rootfs-1g.ext4] [--accept-report] [--backup-dir DIR]

Steps, each checked before the next; on a failure it stops and says where the phone is:
  1. the phone runs main and has committed its boot; the image matches build/out/SHA256SUMS.local; golden accepts
     this host's key (checked read-only from main)
  2. the whole main root is archived to the host (DIR, default ~/.local/share/flip-backup, mode 0700):
     root-<time>.tar, numeric owners; the archive is read back whole before anything else
  3. report: files of the old root that are neither carried (data lines) nor in the image. With any, it stops
     unless --accept-report (read the list first: those files would be gone from main)
  4. reboot into golden (the attempt count set to main's limit), wait for that boot, check it is golden, commit it
     (the watchdog reboots an uncommitted boot after 600 s, golden too: tools/install/phone_steps.py)
  5. write the image to userdata (read back and compared: tools/flip flash), e2fsck -fy, resize2fs
  6. mount it, replace each data path with the archived one (owners, modes and times as they were), unmount
  7. attempt count 0, reboot into main, wait, commit
The archive stays on the host (it holds the person's data and saved Wi-Fi passwords: private, never in git).
"""
import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/install"))
import install  # noqa: E402
from phone_steps import FLIP, MAIN_LIMIT, Stop, check_image, on_committed, partition, reboot_and_wait, sayer, ssh  # noqa: E402

SKIP = ("tmp/", "var/tmp/", "var/cache/", "run/", "var/lib/dpkg/", "var/lib/apt/", "var/lib/dhcp/", "lost+found/")
say = sayer("flip-reflash")


def golden_takes_our_key():
    key = Path.home().joinpath(".ssh/id_ed25519.pub").read_text().split()[1]
    dev = partition("super")
    out = ssh(f"mkdir -p /run/flip-golden-peek && mount -o ro,noload {dev} /run/flip-golden-peek && "
              f"(grep -qF '{key}' /run/flip-golden-peek/root/.ssh/authorized_keys && echo yes || echo no); "
              "umount /run/flip-golden-peek; rmdir /run/flip-golden-peek")
    if out.strip() != "yes":
        raise Stop("the golden root does not accept this host's key: no way back in after the flash")


def archive_main(backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True); os.chmod(backup_dir, 0o700)
    path = backup_dir / f"root-{time.strftime('%Y%m%d-%H%M%S')}.tar"
    with open(path, "wb") as out:
        os.fchmod(out.fileno(), 0o600)
        done = subprocess.run([str(FLIP), "ssh", "tar --one-file-system --numeric-owner -C / -cpf - . 2>/dev/null; "
                               "s=$?; [ $s -le 1 ] && exit 0; exit $s"], stdout=out, timeout=1800)   # 1: files changed while read
    if done.returncode:
        raise Stop("the archive of the main root failed")
    with tarfile.open(path) as archive:
        members = archive.getmembers()                       # read back whole: a cut archive fails here
    if not any(m.name.lstrip("./") == "var/lib/flip" for m in members):
        raise Stop("the archive has no /var/lib/flip: refusing to go on")
    return path, members


def image_listing(image):
    """Every path of the image itself (a build's or an assembled release's: no build tree needed), read through a
    read-only loop mount (it has directories only root may read)."""
    env = dict(os.environ)
    askpass = Path.home() / ".config/flip-sudo/askpass"          # as tools/flip-lib.sh: a host's own askpass helper
    if not env.get("SUDO_ASKPASS") and askpass.is_file():
        env["SUDO_ASKPASS"] = str(askpass)
    with tempfile.TemporaryDirectory(prefix="flip-reflash-image-") as where:
        mounted = subprocess.run(["sudo", "-A", "mount", "-o", "ro,loop,noload", str(image), where], env=env,
                                 capture_output=True, text=True)
        if mounted.returncode:
            raise Stop("the image could not be mounted read-only to list it: " + mounted.stderr.strip())
        try:
            done = subprocess.run(["sudo", "-A", "find", where, "-xdev", "-printf", "%P\\n"], env=env,
                                  capture_output=True, text=True)
        finally:
            subprocess.run(["sudo", "-A", "umount", where], env=env, check=False)
    if done.returncode:
        raise Stop("the image could not be listed")
    return {line for line in done.stdout.splitlines() if line}


def checked_data(paths):
    """The manifest's data paths, relative; each removed and replaced on the new root, so only plain absolute paths
    below / are accepted (never / itself, never "..")."""
    data = []
    for path in paths:
        parts = path.split("/")
        if not path.startswith("/") or path == "/" or any(p in ("", ".", "..") for p in parts[1:]):
            raise Stop(f"manifest data path {path!r} is not a plain absolute path")
        data.append(path[1:])
    return data


def carried(name, data):
    return any(name == d or name.startswith(d + "/") for d in data)


def report(members, data, image):
    """Files of the old root that are neither carried nor in the image (IMAGE: the image tree's paths)."""
    return [name for name in (m.name.lstrip("./") for m in members if not m.isdir())
            if name and not name.startswith(SKIP) and not carried(name, data) and name not in image]


def write_carried(archive_path, data, stream):
    """The archive's entries under the DATA paths, as a tar stream (owners, modes and times as archived); a hard link
    to a file that is not carried becomes its own copy. Returns how many entries."""
    count = 0
    with tarfile.open(archive_path) as old, tarfile.open(fileobj=stream, mode="w|", format=tarfile.GNU_FORMAT) as new:
        for member in old:
            if not carried(member.name.lstrip("./"), data):
                continue
            if member.islnk() and not carried(member.linkname.lstrip("./"), data):
                content = old.extractfile(member).read()       # the Wi-Fi store and its .candidate, for one
                copy = tarfile.TarInfo(member.name); copy.mode, copy.uid, copy.gid = member.mode, member.uid, member.gid
                copy.mtime, copy.size = member.mtime, len(content)
                new.addfile(copy, io.BytesIO(content))
            else:
                new.addfile(member, old.extractfile(member) if member.isfile() else None)
            count += 1
    return count


def restore(archive_path, data, target_dev):
    mount = "/run/flip-new-main"
    ssh(f"mkdir -p {mount} && mount {target_dev} {mount}")
    try:
        for path in data:                                    # the image's version of a data path goes first
            ssh(f"rm -rf {mount}/{path}")
        read, write = os.pipe()
        phone = subprocess.Popen([str(FLIP), "ssh", f"tar --numeric-owner -xpf - -C {mount}"], stdin=read,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.close(read)
        with os.fdopen(write, "wb") as stream:
            count = write_carried(archive_path, data, stream)
        out, err = phone.communicate(timeout=1800)
        if phone.returncode:
            raise Stop(f"restoring the data failed: {err.decode(errors='replace')[-300:]}")
        return count
    finally:
        ssh(f"sync; umount {mount}; rmdir {mount}", check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", default=str(ROOT / "build/out/rootfs-1g.ext4"))
    parser.add_argument("--accept-report", action="store_true")
    parser.add_argument("--backup-dir", default=str(Path.home() / ".local/share/flip-backup"))
    args = parser.parse_args()
    image = Path(args.image).resolve()
    data = checked_data(install.data_paths())
    where = "main (nothing written yet)"
    try:
        # 1
        if not on_committed("main"):
            raise Stop("the phone is not on a committed main boot")
        digest = check_image(image)
        golden_takes_our_key()
        say(f"image {image.name} {digest[:12]}; golden accepts our key")
        # 2
        archive, members = archive_main(Path(args.backup_dir))
        say(f"main root archived: {archive} ({archive.stat().st_size >> 20} MiB, {len(members)} entries)")
        # 3
        lost = report(members, data, image_listing(image))
        if lost:
            print("files of the old main root neither carried nor in the image:", *lost[:200], sep="\n  ")
            if len(lost) > 200:
                print(f"  ... and {len(lost) - 200} more")
            if not args.accept_report:
                raise Stop(f"{len(lost)} files would be gone: read the list; --accept-report to go on")
        say(f"report: {len(lost)} files neither carried nor in the image")
        # 4
        where = "rebooting into golden (main untouched)"
        reboot_and_wait("golden", attempts=MAIN_LIMIT)
        where = "golden (main untouched)"
        say("running on golden")
        # 5
        target = partition("userdata")
        if ssh(f"grep -c '^{target} ' /proc/mounts; true").strip() != "0":
            raise Stop("userdata is mounted on golden: refusing to write it")
        where = "golden, main being written (golden boots until main is restored)"
        flashed = subprocess.run([str(FLIP), "flash", "userdata", str(image)], capture_output=True, text=True, timeout=3600)
        if "VERIFIED userdata" not in flashed.stdout:
            raise Stop(f"writing userdata failed: {flashed.stdout[-300:]}")
        ssh(f"e2fsck -fy {target} >/dev/null 2>&1; s=$?; [ $s -le 1 ] || exit $s; resize2fs {target} >/dev/null 2>&1", timeout=1800)
        say("image written, read back, checked and grown to the partition")
        # 6
        count = restore(archive, data, target)
        say(f"data restored: {count} entries under {len(data)} paths")
        # 7
        where = "rebooting into the new main"
        committed = reboot_and_wait("main", attempts=0)
        say(f"new main booted: {committed}")
    except (Stop, subprocess.TimeoutExpired) as error:
        print(f"flip-reflash: {error}; the phone is on {where}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
