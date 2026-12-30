#!/bin/bash
# Inside the build container (build-rootfs.sh): the root filesystem image from the lock, the manifest and the built files.
#   make-rootfs.sh REPO BUILT MODULES OUT
# Environment: SOURCE_DATE_EPOCH, IMAGE_SIZE, UPDATE_LOCK, OWNER (uid:gid of the results), BUILD_INFO (the text of
# /etc/vortex-image), SERIAL_AUTOLOGIN; /access/{ssh,adb}, /firmware, /nvram and /modem are mounted when given.
set -euo pipefail
repo=$1 built=$2 modules=$3 out=$4
[ -f /.dockerenv ] || { echo "make-rootfs.sh runs in the build container only (build-rootfs.sh)" >&2; exit 1; }
stage=$repo/build/targets/vortex-v3/rootfs/stage.py
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH PYTHONDONTWRITEBYTECODE=1
git config --system --add safe.directory '*'
root=/work/root
query() { dpkg-query --admindir="$root/var/lib/dpkg" -W -f '${Package} ${Version} ${Architecture}\n'; }

mkdir -p /work
python3 -B "$stage" sources | sed 's/https:/http:/' > /work/sources.list
mmdebstrap --mode=root --architectures=arm64 --variant=minbase --include="$(python3 -B "$stage" packages)" \
	--aptopt='Acquire::Retries "8"' --aptopt='Apt::Install-Recommends "false"' \
	trixie "$root" /work/sources.list
rm -f "${root:?}/etc/apt/apt.conf.d/99mmdebstrap"
if [ "${UPDATE_LOCK:-0}" = 1 ]; then
	query | python3 -B "$stage" lock > "$out/debian-arm64.lock"
else
	query | python3 -B "$stage" lock-check
fi

python3 -B "$stage" stage "$root" "$built" /inputs "$modules"
python3 -B "$stage" commands | chroot "$root" /bin/sh
for release in "$root"/usr/lib/modules/*/; do chroot "$root" depmod "$(basename "$release")"; done

# No module of ours starts by itself (udev would load one that matches the device tree): Wi-Fi's need their order and
# launcher, and a charger module stays off until something signed off loads it by name.
{
	echo "# Written by build/targets/vortex-v3/rootfs/make-rootfs.sh: loaded by name only, never automatically"
	{ find "$root"/usr/lib/modules/*/extra -name '*.ko' -printf '%f\n'
	  echo vortex_ccci.ko; } | sed 's/\.ko$//; s/-/_/g; s/^/blacklist /' | sort -u   # the modem: vortex-modem loads it
} > "$root/etc/modprobe.d/vortex-extra.conf"

# Access: public keys only, and no password for anyone
chroot "$root" passwd -l root >/dev/null
if [ -f /access/ssh ]; then install -D -m 0600 /access/ssh "$root/root/.ssh/authorized_keys"; chmod 0700 "$root/root/.ssh"; fi
if [ -f /access/adb ]; then install -m 0640 /access/adb "$root/adb_keys"; fi
if [ "${SERIAL_AUTOLOGIN:-0}" = 1 ]; then
	mkdir -p "$root/etc/systemd/system/serial-getty@ttyGS0.service.d"
	printf '[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin root --keep-baud 115200,57600,38400,9600 - $TERM\n' \
		> "$root/etc/systemd/system/serial-getty@ttyGS0.service.d/10-autologin.conf"
fi
if [ -d /firmware ]; then
	for name in WMT_SOC.cfg WIFI_RAM_CODE_6755 ROMv2_lm_patch_1_0_hdr.bin ROMv2_lm_patch_1_1_hdr.bin; do
		install -m 0644 "/firmware/$name" "$root/usr/lib/firmware/$name"
	done
fi
if [ -d /nvram ]; then install -m 0600 /nvram/WIFI /nvram/BT_Addr "$root/etc/firmware/nvram/"; fi
if [ -d /modem ]; then
	install -d -m 0700 "$root/usr/local/lib/vortex-modem/stock"
	install -m 0600 /modem/payload.tgz /modem/SHA256SUMS "$root/usr/local/lib/vortex-modem/stock/"
	install -m 0700 /modem/property-sink "$root/usr/local/lib/vortex-modem/stock/"
fi
if [ -f /web-profile.tar ]; then      # tools/ux/web/profile.sh. Firefox refuses a profile that a newer Firefox made
	tar -C "$root/usr/share/flip" --owner=0 --group=0 --numeric-owner -xf /web-profile.tar
	made=$(sed -n 's/^LastVersion=\([0-9.]*\)_.*/\1/p' "$root/usr/share/flip/web-profile/compatibility.ini")
	has=$(sed -n 's/^Version=//p' "$root/usr/lib/firefox-esr/application.ini")
	[ -n "$has" ] && [ "${made%esr}" = "${has%esr}" ] || { echo "make-rootfs.sh: the browser profile is Firefox $made's, the image has $has" >&2; exit 1; }
fi
printf '%s\n' "$BUILD_INFO" > "$root/etc/vortex-image"

# Nothing of one phone or of this build: each phone makes its own identity at its first boot
find "${root:?}/etc/ssh" -name 'ssh_host_*' -delete
rm -f "${root:?}/var/lib/dbus/machine-id" "${root:?}/etc/resolv.conf"
for directory in var/lib/apt/lists var/cache/apt var/cache/ldconfig var/log tmp run; do
	find "${root:?}/$directory" -mindepth 1 \( -type f -o -type l -o -type s \) -delete
done
: > "$root/etc/machine-id"
ln -s /run/NetworkManager/resolv.conf "$root/etc/resolv.conf"
mkdir -p "$root/config"
query > "$out/packages.txt"

# The same bytes from the same tree (as build/make-images.sh). Debian's mke2fs reserves the group descriptors to grow to
# 1024 times the size, so the first boot can grow the mounted file system to the whole partition.
seed=$(printf 'vortex-root:%s:%s' "$SOURCE_DATE_EPOCH" "$BUILD_INFO" | sha256sum | cut -d' ' -f1)
uuid() { echo "${1:0:8}-${1:8:4}-4${1:13:3}-8${1:17:3}-${1:20:12}"; }
image=$out/rootfs.ext4
tar --sort=name --format=gnu --mtime="@$SOURCE_DATE_EPOCH" --clamp-mtime --numeric-owner -cf /work/root.tar -C "$root" .
E2FSPROGS_FAKE_TIME=$SOURCE_DATE_EPOCH mkfs.ext4 -q -F -L vortex-root -m 1 -J size=64 -U "$(uuid "${seed:0:32}")" \
	-E "root_owner=0:0,hash_seed=$(uuid "${seed:32:32}")" -d /work/root.tar "$image" "$IMAGE_SIZE"
e2fsck -fn "$image"
chown "$OWNER" "$out"/*
