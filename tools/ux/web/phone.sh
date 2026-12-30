#!/bin/sh
# On the phone, as root, from the test folder (README.md):  phone.sh COMMANDS_FILE [chip]
# A unit with its own mounts, a memory limit and a time limit, so nothing stays mounted or running. chip: OpenGL ES on the graphics chip.
D=/var/tmp/browser-trial R=/var/tmp/browser-trial/root
exec systemd-run --quiet --wait --pipe --collect --unit=browser-trial -p PrivateMounts=yes -p MemoryMax=1100M -p OOMScoreAdjust=900 -p Nice=5 -p RuntimeMaxSec=600 /bin/sh -c "
mkdir -p $R/t $R/run/web; mount --bind $D/t $R/t; mount -t proc proc $R/proc; mount --rbind /sys $R/sys; mount --rbind /dev $R/dev; mount -t tmpfs tmpfs $R/dev/shm -o mode=1777; cp -L /etc/resolv.conf $R/etc/resolv.conf
rm -rf $R/run/web/*; chown -R 64999:64999 $R/run/web $R/home/u; chmod 700 $R/run/web; [ -d $R/home/u/p ] || { cp -a $R/usr/share/flip/web-profile $R/home/u/p; chown -R 64999:64999 $R/home/u/p; }
exec chroot $R setpriv --reuid=64999 --regid=64999 --clear-groups --no-new-privs env HOME=/home/u XDG_RUNTIME_DIR=/run/web MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland LIBGL_ALWAYS_SOFTWARE=1 GTK_IM_MODULE=wayland NO_AT_BRIDGE=1 dbus-run-session python3 /t/drive.py /t/out 240 272 flip-web firefox-esr --profile /home/u/p --kiosk about:blank < $R$1" 2>&1
