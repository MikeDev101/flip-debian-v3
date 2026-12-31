#!/usr/bin/env bash
# Fetch the ready made programs the Vortex V3's images need, all public: Debian's static busybox and e2fsck for the
# recovery, its 32-bit adbd with its libraries for ADB, and Dropbear's source for the recovery's SSH.
#
#   fetch-inputs.sh
#
# Writes $VORTEX_ARTIFACTS/inputs/: busybox-aarch64, e2fsck-aarch64, adbd-recovery/, dropbear-2025.89.tar.bz2. What is
# there already stays as it is. Every download is checked against debian-inputs.lock or the sum below.
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$TARGET/../../../artifacts/vortex-v3}")"
IN=$ART/inputs
DROPBEAR=dropbear-2025.89.tar.bz2
DROPBEAR_SUM=0d1f7ca711cfc336dc8a85e672cab9cfd8223a02fe2da0a4a7aeb58c9e113634
for tool in curl ar tar xz python3; do command -v "$tool" >/dev/null || { echo "fetch-inputs: $tool is not installed" >&2; exit 1; }; done
[ $# = 0 ] || { sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2; }
mkdir -p "$IN"
work=$(mktemp -d "$IN/.fetch.XXXXXX"); trap 'rm -rf "${work:?}"' EXIT
get() {   # URL SHA256 FILE
	curl -fsSL --retry 8 --retry-all-errors --connect-timeout 30 -o "$3" "$1"
	echo "$2  $3" | sha256sum -c --quiet || { echo "fetch-inputs: $1 is not the file expected" >&2; exit 1; }
}

if [ ! -s "$IN/$DROPBEAR" ]; then
	get "https://matt.ucc.asn.au/dropbear/releases/$DROPBEAR" "$DROPBEAR_SUM" "$work/$DROPBEAR"
	mv "$work/$DROPBEAR" "$IN/$DROPBEAR"
fi

if [ ! -s "$IN/busybox-aarch64" ] || [ ! -s "$IN/e2fsck-aarch64" ] || [ ! -s "$IN/adbd-recovery/SHA256SUMS" ]; then
	base=https://snapshot.debian.org/archive/debian/$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
	while read -r sum path; do
		case $sum in ""|\#*) continue ;; esac
		arch=${path%.deb}; arch=${arch##*_}
		mkdir -p "$work/$arch"
		get "$base/$path" "$sum" "$work/package.deb"
		ar p "$work/package.deb" data.tar.xz | tar -xJ -C "$work/$arch"
	done < "$TARGET/debian-inputs.lock"
	[ -s "$IN/busybox-aarch64" ] || install -m 0755 "$work/arm64/usr/bin/busybox" "$IN/busybox-aarch64"
	[ -s "$IN/e2fsck-aarch64" ] || install -m 0755 "$work/arm64/usr/sbin/e2fsck.static" "$IN/e2fsck-aarch64"
	if [ ! -s "$IN/adbd-recovery/SHA256SUMS" ]; then
		bundle=$work/adbd-recovery root=$work/armhf
		mkdir -p "$bundle/lib"
		install -m 0755 "$root/usr/lib/android-sdk/platform-tools/adbd" "$bundle/adbd"
		# exactly the libraries it loads, and theirs
		wanted=$bundle/adbd
		while [ -n "$wanted" ]; do
			more=
			for library in $(for file in $wanted; do python3 -B "$TARGET/tools/elf-needed.py" "$file"; done | sort -u); do
				[ ! -e "$bundle/lib/$library" ] || continue
				found=$(find "$root/usr/lib" -name "$library" | head -n 1)
				[ -n "$found" ] || { echo "fetch-inputs: no $library in debian-inputs.lock's packages" >&2; exit 1; }
				install -m 0755 "$(realpath "$found")" "$bundle/lib/$library"
				more="$more $bundle/lib/$library"
			done
			wanted=$more
		done
		(cd "$bundle" && sha256sum adbd lib/* > SHA256SUMS)
		mkdir -p "$IN/adbd-recovery"
		cp -r "$bundle/." "$IN/adbd-recovery/"
	fi
fi
echo "PASS: the public inputs are in $IN"
