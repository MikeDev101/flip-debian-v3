#!/bin/bash
# Configure the Debian trixie armhf rootfs (build/bootstrap-rootfs.sh) for the TCL flip.
# Run as root:
#   FLIP_ROOT_AUTHORIZED_KEYS=/path/to/keys.pub configure-rootfs.sh [--packages] <rootfs-dir>
#   FLIP_NO_REMOTE_ACCESS=1 configure-rootfs.sh [--packages] <rootfs-dir>
# --packages: only install the manifest's packages (build-all.sh does this first: flipterm links libvterm.a and
# takes its font from the rootfs).
set -euo pipefail
MODE=all; [ "${1:-}" = --packages ] && { MODE=packages; shift; }
[ $# -eq 1 ] || { echo "usage: FLIP_ROOT_AUTHORIZED_KEYS=<pubkey-file> $0 [--packages] <rootfs-dir>" >&2; exit 2; }
R=$(realpath "$1")
HERE=$(dirname "$(realpath "$0")")
M=$HERE/../tools/install/install.py   # the one install manifest, shared with tools/flip-deploy.sh
[ -x "$R/sbin/init" ] || { echo "not a rootfs: $R" >&2; exit 1; }
python3 "$HERE/provision-rootfs-access.py" --check "$R"
if [ "$MODE" = all ]; then
# The stock Android runtime is copied to /opt/android below. Refuse a missing or partial one before anything is
# changed: without it the phone has no radio, Wi-Fi, Bluetooth, audio or camera.
python3 -I "$HERE/../tools/platform/android-rt/android-rt-check.py" "$HERE/android-rt"
# Every source of the manifest is present before anything is changed (the plan is checked, then discarded).
python3 -I "$M" list >/dev/null
fi

chroot "$R" /bin/true || { echo "cannot run the armhf rootfs: the host needs qemu-user-static with binfmt" >&2; exit 1; }
# The Debian packages, exactly tools/install/debian.lock: each one missing or at another version is installed from
# the lock's snapshots (an apt source list of the build's own, never the image's), then the root must equal the lock.
query() { chroot "$R" dpkg-query -W -f '${Package} ${Version} ${Architecture}\n'; }
want=$(query | python3 -I "$M" lock-install)
if [ -n "$want" ]; then
	mkdir -p "$R/tmp/flip-snapshot.d"
	python3 -I "$M" sources > "$R/tmp/flip-snapshot.list"
	APT=(apt-get -o Dir::Etc::SourceList=/tmp/flip-snapshot.list -o Dir::Etc::SourceParts=/tmp/flip-snapshot.d)
	chroot "$R" "${APT[@]}" update -qq
	DEBIAN_FRONTEND=noninteractive chroot "$R" "${APT[@]}" install -y -qq --no-install-recommends --allow-downgrades $want
	rm -rf "$R/tmp/flip-snapshot.list" "$R/tmp/flip-snapshot.d"
fi
# the packages the image once had (the manifest's retired lines): a tree built before they left is the same as one
# built from scratch after
retired=$(for p in $(python3 -I "$M" retired); do if chroot "$R" dpkg -s "$p" >/dev/null 2>&1; then echo "$p"; fi; done)
[ -z "$retired" ] || DEBIAN_FRONTEND=noninteractive chroot "$R" apt-get purge -y -qq $retired
query | python3 -I "$M" lock-check
[ "$MODE" = all ] || { echo "packages of $R installed"; exit 0; }

# time zone: UTC until the network gives one (flip-nitz) or Settings sets it, as stock (GMT while unset); kept over a
# reflash (manifest data lines)
echo "Etc/UTC" > "$R/etc/timezone"
ln -sfn "/usr/share/zoneinfo/Etc/UTC" "$R/etc/localtime"

echo flip > "$R/etc/hostname"
cat > "$R/etc/hosts" <<'EOF'
127.0.0.1	localhost
127.0.1.1	flip
::1		localhost ip6-localhost ip6-loopback
EOF

cat > "$R/etc/fstab" <<'EOF'
# root is mounted rw by the boot ramdisk (loop over the tail of 'super')
/dev/root	/		ext4	defaults,noatime	0 0
proc		/proc		proc	defaults		0 0
tmpfs		/tmp		tmpfs	defaults,nosuid,size=64m	0 0
EOF

cat > "$R/etc/apt/sources.list" <<'EOF'
deb http://deb.debian.org/debian trixie main contrib non-free non-free-firmware
deb http://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware
deb http://deb.debian.org/debian-security trixie-security main contrib non-free non-free-firmware
EOF

# no VTs on this kernel: drop tty gettys, log in over the USB serial gadget instead
sed -i -E 's/^([1-6]:[0-9]+:respawn:.*getty.*tty[1-6])$/#\1/' "$R/etc/inittab"
grep -q ttyGS0 "$R/etc/inittab" || \
	echo 'GS0:2345:respawn:/sbin/getty -L 115200 ttyGS0 vt100' >> "$R/etc/inittab"

# the phone UI session (flip-session respawns flip-ui); runlevel 4 is power-off charging (the ramdisk starts it when
# the bootloader booted to charge): flip-charger instead, and only the services 4 lists (Default-Start, and the
# override for Debian's bluetooth in /etc/insserv/overrides)
sed -i '/^FT:/d; /^CH:/d' "$R/etc/inittab"
echo 'FT:235:respawn:/usr/local/bin/flip-session' >> "$R/etc/inittab"
echo 'CH:4:respawn:/usr/local/sbin/flip-charger' >> "$R/etc/inittab"

# Everything of the phone (tools/install/manifest.txt): the overlay, the stock Android runtime (checked complete
# above; the kernel cmdline has firmware_class.path=/vendor/firmware and the binaries expect /system/bin/linker),
# built programs, kernel modules, scripts and data; then its commands (services, depmod) inside the rootfs.
python3 -I "$M" retire "$R"         # what an earlier configuration installed and the manifest no longer does
python3 -I "$M" stage "$R"
python3 -I "$M" commands | chroot "$R" /bin/sh
mkdir -p "$R/state"

# ssh and root credentials: locked root password, operator-provisioned public key(s) only
python3 "$HERE/provision-rootfs-access.py" --apply "$R"

# No per-device identity in the image: flip-firstboot makes the SSH host keys and machine-id on each
# phone at its first boot.
rm -f "$R"/etc/ssh/ssh_host_*
: > "$R/etc/machine-id"
rm -f "$R/var/lib/dbus/machine-id"

# locale
sed -i 's/^# *en_US.UTF-8/en_US.UTF-8/' "$R/etc/locale.gen"
chroot "$R" locale-gen >/dev/null
echo 'LANG=en_US.UTF-8' > "$R/etc/default/locale"

# Request wrappers use the same installer as a running-phone deploy. The
# existing radio shutdown client owns the stop record before filesystem teardown.
python3 "$HERE/../tools/platform/power-provenance/install-power-provenance.py" \
    --root "$R" --binary "$HERE/tools/flip-power-record" install

# keep it small
chroot "$R" apt-get clean
rm -rf "$R/var/lib/apt/lists/"* "$R/debootstrap"
# debootstrap's own log is the build machine's: its paths, its user
rm -f "$R/var/log/bootstrap.log"
echo "configured $R"
