#!/usr/bin/env python3
"""The complete corresponding source of a release's binaries, as one archive beside it (build/release.sh): what the
GPL and LGPL ask of whoever hands out the binaries, here at hand instead of on someone else's server.

  release-sources.py ROOTFS OUTPUT.tar

- every Debian source package behind the root's binary packages (dpkg-query in ROOTFS: ${source:Package} and
  ${source:Version}), fetched from snapshot.debian.org and checked against the SHA-1 its index gives;
- TCL's kernel source release the Bluetooth modules are built from (build/build-bt-modules.sh: its SHA-256);
- the FFmpeg release flip-ffmpeg is built from (tools/build-media.sh: its SHA-256).
This project's own source, the kernel configuration and patches included, is the release's commit (its tag).
Downloads land in build/dl/sources (kept: a second run fetches nothing)."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build/dl/sources"
SNAPSHOT = "https://snapshot.debian.org"


def fetch(url, path, check):
    """URL into PATH unless PATH is there and passes CHECK(bytes); retried; refused unless CHECK passes."""
    if path.is_file() and check(path.read_bytes()):
        return
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=300) as answer:
                data = answer.read()
            break
        except OSError:
            if attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))
    if not check(data):
        raise SystemExit(f"release-sources: {url} does not match its checksum")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_bytes(data)
    temporary.replace(path)


def debian_sources(rootfs):
    listed = subprocess.run(["sudo", "-A", "chroot", str(rootfs), "dpkg-query", "-W", "-f",
                             "${source:Package} ${source:Version}\n"], capture_output=True, text=True, check=True).stdout
    files = []
    for name, version in sorted({tuple(line.split()) for line in listed.splitlines() if line.strip()}):
        index = json.load(urllib.request.urlopen(f"{SNAPSHOT}/mr/package/{name}/{urllib.parse.quote(version)}/srcfiles"
                                                 "?fileinfo=1", timeout=120))
        for entry in index["result"]:
            info = next(i for i in index["fileinfo"][entry["hash"]] if i["archive_name"] == "debian") \
                if any(i["archive_name"] == "debian" for i in index["fileinfo"][entry["hash"]]) else index["fileinfo"][entry["hash"]][0]
            sha1 = entry["hash"]
            url = f"{SNAPSHOT}/archive/{info['archive_name']}/{info['first_seen']}{info['path']}/{info['name']}"
            path = CACHE / "debian" / info["name"]
            fetch(url, path, lambda data, sha1=sha1: hashlib.sha1(data).hexdigest() == sha1)
            files.append(path)
    return files


def tcl_pin():
    """(file name, SHA-256) of TCL's kernel source release, as build/build-bt-modules.sh pins it."""
    text = (ROOT / "build/build-bt-modules.sh").read_text()
    return (re.search(r"^TARBALL=(\S+)$", text, re.M).group(1),
            re.search(r"^SHA256=([0-9a-f]{64})$", text, re.M).group(1))


def ffmpeg_pin():
    """(version, SHA-256) of the FFmpeg release, as tools/build-media.sh pins it."""
    text = (ROOT / "tools/build-media.sh").read_text()
    return (re.search(r"^VERSION=(\S+)$", text, re.M).group(1),
            re.search(r"printf '%s  %s\\n' ([0-9a-f]{64}) \"\$ARCHIVE\"", text).group(1))


def main(argv):
    if len(argv) != 3:
        raise SystemExit(__doc__)
    rootfs, output = Path(argv[1]), Path(argv[2])
    files = debian_sources(rootfs)
    tcl, tcl_sha = tcl_pin()
    path = CACHE / tcl
    local = ROOT / tcl
    if local.is_file() and not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(local.read_bytes())
    fetch(f"https://downloads.sourceforge.net/project/tcl-mobile/{tcl}", path,
          lambda data: hashlib.sha256(data).hexdigest() == tcl_sha)
    files.append(path)
    version, ff_sha = ffmpeg_pin()
    path = CACHE / f"ffmpeg-{version}.tar.xz"
    built = ROOT / f"build/dl/ffmpeg-{version}.tar.xz"
    if built.is_file() and not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(built.read_bytes())
    fetch(f"https://ffmpeg.org/releases/ffmpeg-{version}.tar.xz", path,
          lambda data: hashlib.sha256(data).hexdigest() == ff_sha)
    files.append(path)
    with tarfile.open(output, "w", format=tarfile.GNU_FORMAT) as archive:
        for path in sorted(files, key=lambda p: (p.parent.name, p.name)):
            info = archive.gettarinfo(str(path), arcname=f"{output.stem}/{path.parent.name if path.parent != CACHE else ''}/{path.name}".replace("//", "/"))
            info.uid = info.gid = 0; info.uname = info.gname = ""; info.mtime = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
            with open(path, "rb") as stream:
                archive.addfile(info, stream)
    print(f"release-sources: {len(files)} files, {output.stat().st_size >> 20} MiB in {output}")


if __name__ == "__main__":
    main(sys.argv)
