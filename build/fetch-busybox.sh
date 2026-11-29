#!/bin/sh
# Fetch the pinned static BusyBox (Debian trixie busybox-static 1:1.37.0-6+b9, armhf) used by the boot ramdisk
# (mkboot.sh) and the rootfs (/usr/local/sbin/busybox: mdev hotplug, udhcpd). snapshot.debian.org keeps the exact
# package forever; the checksum refuses anything else.
set -eu
cd "$(dirname "$0")"
URL=https://snapshot.debian.org/archive/debian/20260712T202631Z/pool/main/b/busybox/busybox-static_1.37.0-6+b9_armhf.deb
SHA256=8b35210e08d559ecc0ddb660dd96f6f9694f69eb27f1dc608f5eeda56d94509e
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
curl -sSfL --retry 5 --retry-delay 3 --retry-all-errors "$URL" -o "$work/busybox-static.deb"
echo "$SHA256  $work/busybox-static.deb" | sha256sum -c --quiet
dpkg-deb --fsys-tarfile "$work/busybox-static.deb" | tar -xO ./usr/bin/busybox > "$work/busybox"
chmod 0755 "$work/busybox"
mv "$work/busybox" busybox.static
