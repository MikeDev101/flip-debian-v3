#!/bin/sh
# trial.sh ENGINE URL NAME SECONDS, as a systemd unit with its own mounts, so nothing stays mounted
R=/var/tmp/browser-trial/root; B=/var/tmp/browser-trial/t
exec systemd-run --quiet --wait --pipe --collect --unit=browser-trial -p PrivateMounts=yes -p MemoryMax=1100M -p OOMScoreAdjust=900 -p Nice=5 -p RuntimeMaxSec=300 /bin/sh -c "
mkdir -p $R/t; mount --bind $B $R/t; mount -t proc proc $R/proc; mount --rbind /sys $R/sys; mount --rbind /dev $R/dev; mount -t tmpfs tmpfs $R/dev/shm -o mode=1777; mount --bind /run/NetworkManager/resolv.conf $R/etc/resolv.conf 2>/dev/null || cat /etc/resolv.conf > $R/etc/resolv.conf
exec chroot $R setpriv --reuid=64999 --regid=64999 --clear-groups bash /t/inside.sh '$1' '$2' '$3' '$4'"
