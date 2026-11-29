#!/bin/bash
# Make the Debian root from nothing: trixie armhf with the manifest's base packages, bootstrapped from the first
# snapshot of tools/install/debian.lock, so a build next year gets the packages the phone has. configure-rootfs.sh
# then installs the rest of the lock and refuses a root that differs from it. build-all.sh runs this when
# build/rootfs does not exist yet. Run as root:  bootstrap-rootfs.sh DIR   (refuses an existing DIR)
set -euo pipefail
[ $# -eq 1 ] || { echo "usage: $0 <new-rootfs-dir>" >&2; exit 2; }
R=$1
M=$(dirname "$(realpath "$0")")/../tools/install/install.py
[ ! -e "$R" ] || { echo "$R exists: bootstrap makes a new root only" >&2; exit 1; }
include=$(python3 -I "$M" base | paste -sd, -)
snapshot=$(python3 -I "$M" snapshot)
debootstrap --arch=armhf --variant=minbase --foreign --include="$include" --exclude=systemd-sysv \
	trixie "$R" "https://snapshot.debian.org/archive/debian/$snapshot"
chroot "$R" /debootstrap/debootstrap --second-stage
echo "bootstrapped $R from snapshot $snapshot"
