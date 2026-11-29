#!/bin/bash
# The stage-1 bring-up root: a copy of the configured image tree cut down to what tools/install/manifest.txt marks
# for it (base packages and what they depend on, bringup destinations). Run as root, after configure-rootfs.sh:
#   bringup-rootfs.sh <image-tree> <bring-up-tree>
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 <image-tree> <bring-up-tree>" >&2; exit 2; }
SRC=$(realpath "$1"); DST=$(realpath -m "$2")
M=$(dirname "$(realpath "$0")")/../tools/install/install.py
[ -x "$SRC/sbin/init" ] || { echo "not a rootfs: $SRC" >&2; exit 1; }
[ "$SRC" != "$DST" ] || { echo "the bring-up tree must be another directory" >&2; exit 1; }
rm -rf --one-file-system "$DST"
cp -a "$SRC" "$DST"
python3 -I "$M" bringup "$DST" | chroot "$DST" /bin/sh
# apt and dpkg logged the purge with the time of day: keep the image's own logs, so the result depends on SRC only
rm -rf "$DST/var/log"
cp -a "$SRC/var/log" "$DST/var/log"
echo "bring-up root $DST"
