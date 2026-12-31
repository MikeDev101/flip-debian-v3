#!/usr/bin/env bash
# Build the arm64 Debian root filesystem image of the Vortex V3, in a container (Docker): nothing is installed on this
# computer, no root is needed beyond Docker's, and no phone is touched. build-image.sh runs this.
#
#   build-rootfs.sh [--update-lock]
#
# Writes $VORTEX_ARTIFACTS/rootfs/: rootfs.ext4 (raw ext4, smaller than the partition: it grows at the first boot) and
# packages.txt. Environment, all optional:
#   VORTEX_SSH_KEYS      public key file for root over SSH       (default ~/.ssh/id_ed25519.pub; "none" for no access)
#   VORTEX_ADB_KEYS      public key file for ADB                 (default ~/.android/adbkey.pub; "none" for no ADB)
#   VORTEX_WIFI_FIRMWARE directory with the stock Wi-Fi firmware of the owner's own phone. Not redistributable: an image
#                        with it is for that owner only, and says so in /etc/vortex-image
#   VORTEX_PHONE_NVRAM   directory with that phone's Wi-Fi and Bluetooth calibration and addresses, as
#                        "scripts/vortex-nvram.py --output DIR" writes it. The same holds for the image
#   VORTEX_MODEM_SERVICES directory with the stock modem file services, as "scripts/vortex-ccci-stock/services.sh pack DIR"
#                        writes it. MediaTek's programs: an image with them is for the owner only
#   VORTEX_CARRIER_SETTINGS=none   an image without the carriers' settings of the stock firmware (tools/telephony/carrierconfig/stock,
#                        not in Git). Built in rules then hold for every carrier
#   VORTEX_WEB_PROFILE   web-profile.tar of tools/ux/web/profile.sh, or "none" (the browser's first start is slower then).
#                        Default: made here with the lock's Firefox, about ten minutes, and kept in $VORTEX_ARTIFACTS/web-profile
#   VORTEX_SERIAL_AUTOLOGIN=1   a root shell on the USB serial console without a password
#   VORTEX_ROOTFS_SIZE   size of the image (default 1536M)
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(realpath "$TARGET/../../..")"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$ROOT/artifacts/vortex-v3}")"
OUT="$ART/rootfs"
UPDATE_LOCK=0
case "${1:-}" in "") ;; --update-lock) UPDATE_LOCK=1 ;; *) sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2 ;; esac

die() { echo "build-rootfs: $*" >&2; exit 1; }
for path in "$ART/inputs/adbd-recovery/adbd" "$ART/modules" "$ART/wireless/build/mtk_stp_launcher"; do
	[ -e "$path" ] || die "missing $path: run build-boot.sh first (docs/platform/vortex-v3/IMAGE.md)"
done
carriers=yes stock=$ROOT/tools/telephony/carrierconfig/stock
case "${VORTEX_CARRIER_SETTINGS:-}" in
	none) carriers=no ;;
	"") [ -s "$stock/defaults.json" ] || die "no carrier settings in $stock (docs/platform/vortex-v3/IMAGE.md), and no VORTEX_CARRIER_SETTINGS=none" ;;
	*) die "VORTEX_CARRIER_SETTINGS can only be none" ;;
esac
(cd "$ART/inputs/adbd-recovery" && sha256sum -c --quiet SHA256SUMS)
[ -d "$ROOT/build/gui/lvgl" ] || "$ROOT/build/gui/fetch-lvgl.sh"

source "$TARGET/build.env"
snapshot=$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
docker build -q --target build --build-arg SNAPSHOT="$snapshot" -t vortex-v3-rootfs:"$snapshot" - < "$TARGET/rootfs/Dockerfile" >/dev/null

SOURCE_DATE_EPOCH=$(git -C "$ROOT" log -1 --format=%ct)
revision=$(git -C "$ROOT" rev-parse HEAD)
[ -z "$(git -C "$ROOT" status --porcelain -- build tools scripts)" ] || revision="$revision+changes"
mounts=(-v "$ROOT:/src:ro" -v "$(realpath "$ART/inputs"):/inputs:ro" -v "$ART/modules:/modules:ro" -v "$OUT:/out"
	-v "$ART/wireless/build/mtk_stp_launcher:/launcher:ro")
# a git worktree's .git is a file naming the main checkout's: that one too, at its own path, for stage.py's git
common=$(realpath "$(git -C "$ROOT" rev-parse --git-common-dir)")
[ ! -f "$ROOT/.git" ] || mounts+=(-v "$common:$common:ro")
lvgl=$(realpath "$ROOT/build/gui/lvgl")       # and LVGL, where a worktree links to the main checkout's
[ ! -L "$ROOT/build/gui/lvgl" ] || mounts+=(-v "$lvgl:$lvgl:ro")
key() {   # NAME FILE: mount a public key file, refusing anything that is not one
	[ "$2" != none ] || return 0
	[ -s "$2" ] || die "no $1 public key at $2 (set VORTEX_${1^^}_KEYS, or none)"
	! grep -q 'PRIVATE KEY' "$2" || die "$2 is a private key"
	mounts+=(-v "$(realpath "$2"):/access/$1:ro")
}
key ssh "${VORTEX_SSH_KEYS:-$HOME/.ssh/id_ed25519.pub}"
key adb "${VORTEX_ADB_KEYS:-$HOME/.android/adbkey.pub}"
firmware=no
if [ -n "${VORTEX_WIFI_FIRMWARE:-}" ]; then
	firmware="yes (the owner's own; do not distribute this image)"
	mounts+=(-v "$(realpath "$VORTEX_WIFI_FIRMWARE"):/firmware:ro")
fi
profile=${VORTEX_WEB_PROFILE:-$ART/web-profile/web-profile.tar}
if [ -z "${VORTEX_WEB_PROFILE:-}" ]; then      # the browser's prepared profile, made again when what it is made from changes
	inputs=$( (echo "$snapshot"; cd "$ROOT"; sha256sum build/web/* tools/ux/web/{Dockerfile,profile.sh,prepare.sh,drive.py}) | sha256sum)
	if [ ! -s "$profile" ] || [ "$(cat "$ART/web-profile/inputs" 2>/dev/null)" != "$inputs" ]; then
		rm -f "$ART/web-profile/inputs"
		SNAPSHOT=$snapshot "$ROOT/tools/ux/web/profile.sh" "$ART/web-profile"
		echo "$inputs" > "$ART/web-profile/inputs"
	fi
fi
if [ "$profile" != none ]; then
	[ -s "$profile" ] || die "no browser profile at $profile"
	mounts+=(-v "$(realpath "$profile"):/web-profile.tar:ro")
fi
calibration=no
if [ -n "${VORTEX_PHONE_NVRAM:-}" ]; then
	for record in WIFI BT_Addr; do [ -s "$VORTEX_PHONE_NVRAM/$record" ] || die "no $record in $VORTEX_PHONE_NVRAM"; done
	calibration="yes (one phone's identity; do not distribute this image)"
	mounts+=(-v "$(realpath "$VORTEX_PHONE_NVRAM"):/nvram:ro")
fi
modem=no
if [ -n "${VORTEX_MODEM_SERVICES:-}" ]; then
	(cd "$VORTEX_MODEM_SERVICES" && sha256sum -c --quiet SHA256SUMS) || die "$VORTEX_MODEM_SERVICES is not what services.sh pack writes"
	modem="yes (the owner's own; do not distribute this image)"
	mounts+=(-v "$(realpath "$VORTEX_MODEM_SERVICES"):/modem:ro")
fi
info="image=vortex-v3-arm64
release=$(python3 -B "$ROOT/tools/install/release.py")
revision=$revision
debian_snapshot=$snapshot
vendor_wifi_firmware=$firmware
phone_calibration=$calibration
vendor_modem_services=$modem
vendor_carrier_settings=$carriers"

mkdir -p "$OUT"
rm -f "${OUT:?}/rootfs.ext4" "${OUT:?}/packages.txt"     # a build that fails leaves no image of an earlier one
docker run --rm "${mounts[@]}" -e SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" -e UPDATE_LOCK="$UPDATE_LOCK" \
	-e OWNER="$(id -u):$(id -g)" -e IMAGE_SIZE="${VORTEX_ROOTFS_SIZE:-1536M}" -e BUILD_INFO="$info" \
	-e BUILD_JOBS="$BUILD_JOBS" -e CARRIER_SETTINGS="$carriers" -e SERIAL_AUTOLOGIN="${VORTEX_SERIAL_AUTOLOGIN:-0}" \
	--cap-add SYS_ADMIN --security-opt apparmor=unconfined --security-opt seccomp=unconfined \
	vortex-v3-rootfs:"$snapshot" bash -euo pipefail -c '
		/src/build/targets/vortex-v3/rootfs/compile-userspace.sh /src /work/built
		install -m 0755 /launcher /work/built/mtk_stp_launcher
		/src/build/targets/vortex-v3/rootfs/make-rootfs.sh /src /work/built /modules /out'
if [ "$UPDATE_LOCK" = 1 ]; then
	mv "$OUT/debian-arm64.lock" "$TARGET/rootfs/debian-arm64.lock"
	echo "updated rootfs/debian-arm64.lock"
fi
ls -lh "$OUT/rootfs.ext4"
