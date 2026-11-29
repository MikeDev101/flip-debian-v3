#!/bin/bash
# Stage 1 (starts on rooted stock Android, writes super only in our rescue ramdisk):
#  - refuse unless the stock firmware family (lk version, ro.boot.bootloader) is in the model table and agrees
#    with the model the running stock Android reports
#  - read this unit's own 'super' layout (LP metadata, first MiB) and size (partition table), and place the
#    Debian bring-up rootfs in the last 436 MiB of super (tools/lpsuper.py). Refuse when any stock extent,
#    in any metadata copy, reaches into that slot, when the sizes disagree, or when the image does not fit.
#    Never writes anything else: the unit's own modem, lk, preloader, NVRAM and calibration stay as they are.
#  - under an Android-side one-writer lock (/dev, gone at reboot), write and read back flip-rescue.img in recovery
#    only, then boot it: no stock OTA/framework process can run there to allocate in super
#  - in rescue: require the RAM-root rescue markers, the same eMMC CID, super size and LP metadata, take the rescue
#    one-writer lock (/run), then write/verify the tail, write/verify flip-boot-in-recovery.img -> recovery, reboot to it and
#    require SSH arrival at the legacy root on the same CID. Tests: tools/platform/multi-model/test_rescue_*.py
set -euo pipefail
umask 077
B=$(dirname "$(realpath "$0")")/../build/out
ROOTFS=$B/rootfs-432m.ext4
BOOTIMG=$B/flip-boot-in-recovery.img   # the boot ramdisk with recovery's footer: stage 1 boots it from recovery
ROOTFS=${FLIP_BRINGUP_ROOTFS:-$ROOTFS}
BOOTIMG=${FLIP_BOOT_IMG:-$BOOTIMG}
RESCUEIMG=${FLIP_RESCUE_IMG:-$B/flip-rescue.img}
T=$(dirname "$(realpath "$0")")
CONTROL=${FLIP_STAGE1_CONTROL:-$T/flip}
MODELS=$T/../build/rootfs-overlay/usr/share/flip/models/models.tsv
for f in "$ROOTFS" "$BOOTIMG" "$RESCUEIMG" "$MODELS" "$T/lpsuper.py" "$CONTROL"; do
	[ -s "$f" ] || { echo "missing $f" >&2; exit 1; }
done
# Both go to recovery, so both must carry recovery's AVB footer: on boot's, the bootloader resets in a loop and
# the phone never reaches the bring-up root (seen on a 4058G with flip-boot.img in recovery).
for f in "$RESCUEIMG" "$BOOTIMG"; do
	[ "$(python3 -I "$T/avb-footer.py" --name "$f")" = recovery ] ||
		{ echo "$f is not made for the recovery partition (tools/avb-footer.py --name); nothing written" >&2; exit 1; }
done

transport=adb
locked=0
android_locked=0
reboot_requested=0
token=$(python3 -I -c 'import secrets; print(secrets.token_hex(16))')
state=/run/flip-stage1
android_lock=/dev/flip-stage1.lock
staged=/data/local/tmp/flip-stage1-$token.img
work=$(mktemp -d)
rsh() {
	if [ "$transport" = adb ]; then
		local b
		b=$(printf '%s' "$1" | base64 -w0)
		adb shell "echo $b | base64 -d | su -c sh"
	else
		# The shared rescue helper owns framing and remote exit-status checks.
		FLIP_RESCUE_WAIT=1 "$CONTROL" rescue-sh "$1"
	fi
}
refuse() { echo "REFUSED: $*" >&2; exit 1; }
cleanup() {
	local rc=$? uncertain=0
	trap - EXIT
	if [ "$locked" = 1 ]; then
		# A dead coordinator can leave children behind. Find the actual workers
		# by their inherited random owner tag, never by a stale PID alone.
		if ! rsh "set -eu; set -o pipefail
[ \"\$(cat $state/owner 2>/dev/null)\" = '$token' ]
session=\$(cat $state/session 2>/dev/null || true)
case \$session in ''|*[!0-9]*) session= ;; esac
owned_groups() {
 for e in /proc/[0-9]*/environ; do
  before=\$(awk '{print \$6, \$22}' \"\${e%/environ}/stat\" 2>/dev/null || true)
  [ -n \"\$before\" ] || continue
  if [ -n \"\$session\" ] && [ \"\${before%% *}\" != \"\$session\" ]; then continue; fi
  if ! values=\$(tr '\\000' '\\n' 2>/dev/null < \"\$e\"); then
   [ ! -e \"\${e%/environ}/stat\" ] || return 1
   continue
  fi
  if printf '%s\\n' \"\$values\" | grep -Fx 'FLIP_STAGE1_OWNER=$token' >/dev/null; then
   row=\$(awk '{print \$5, \$6, \$22}' \"\${e%/environ}/stat\" 2>/dev/null || true)
   set -- \$row
   [ \$# -eq 3 ] && [ \"\$before\" = \"\$2 \$3\" ] || continue
   case \$1 in ''|*[!0-9]*) return 1 ;; esac
   [ \$1 -gt 1 ] && [ \$2 -gt 1 ] || return 1
   printf '%s\\n' \"\$1\"
  fi
 done
}
for signal in TERM KILL; do
 groups=\$(owned_groups | sort -u)
 for g in \$groups; do kill -\$signal -- -\$g 2>/dev/null || true; done
 sleep .1
done
remaining=\$(owned_groups)
[ -z \"\$remaining\" ] || { echo 'Rescue writer still active; lock retained' >&2; exit 1; }
rm -rf $state" >/dev/null; then
			echo 'Could not confirm rescue writer cleanup. Its lock is retained; do not start another writer.' >&2
			uncertain=1
			[ "$rc" -ne 0 ] || rc=1
		fi
	fi
	if [ "$android_locked" = 1 ] && ! rsh "rm -f $staged
[ \"\$(cat $android_lock/owner 2>/dev/null)\" = '$token' ] && rm -rf $android_lock" >/dev/null; then
		echo "Could not release the Android installer lock $android_lock; it clears when the handset reboots." >&2
		[ "$rc" -ne 0 ] || rc=1
	fi
	rm -rf "$work"
	if [ "$rc" -ne 0 ]; then
		if [ "$reboot_requested" = 1 ]; then
			echo 'Final reboot request was attempted; arrival at the expected root is not confirmed. Inspect the handset state before stage 2.' >&2
		elif [ "$uncertain" = 1 ]; then
			echo 'Do not reboot or retry until the active writer has been inspected and stopped.' >&2
		else
			echo 'No final reboot requested. Inspect the error before retrying. To restart stage 1 from rescue, use tools/flip reboot to return to the untouched stock boot partition.' >&2
		fi
	fi
	exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

echo "waiting for adb..."
timeout 180 adb wait-for-device || refuse "adb handset did not become reachable"
if [ -z "${ANDROID_SERIAL:-}" ]; then
	ANDROID_SERIAL=$(adb get-serialno | tr -d '\r\n')
	[[ $ANDROID_SERIAL =~ ^[A-Za-z0-9_.:-]+$ ]] && [ "$ANDROID_SERIAL" != unknown ] || refuse "cannot select exactly one adb handset"
	export ANDROID_SERIAL
fi
boot_deadline=$((SECONDS + 180))
until [ "$(timeout 10 adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ]; do
	[ "$SECONDS" -lt "$boot_deadline" ] || refuse "stock boot did not finish"
	sleep 2
done
[[ $(rsh id) == *uid=0\(* ]] || refuse "no root via su"

# 1. model family: lk version prefix (same table flip-model uses at boot) against the running stock Android
lk=$(adb shell getprop ro.boot.bootloader | tr -d '\r')
stock_model=$(adb shell getprop ro.product.model | tr -d '\r')
[[ $lk =~ ^U([A-Z]{2})[A-Z0-9]{3,13}$ ]] || refuse "unrecognised stock bootloader version '$lk'"
row=$(awk -F '\t' -v k="${BASH_REMATCH[1]}" '!/^#/ && $1 == k { print; exit }' "$MODELS")
[ -n "$row" ] || refuse "firmware family '${BASH_REMATCH[1]}' (lk $lk) is not supported"
family=$(cut -f2 <<< "$row")
[ "$stock_model" = "$family" ] || refuse "lk $lk maps to $family but stock Android reports '$stock_model'"
echo "model family $family (lk $lk, evidence $(cut -f4 <<< "$row"))"

# 2. layout: the unit's own LP metadata and partition size decide where the bring-up rootfs may go
meta=$work/metadata
super_bytes=$(rsh 'blockdev --getsize64 /dev/block/by-name/super' | tr -d '\r')
[[ $super_bytes =~ ^[0-9]+$ ]] || refuse "cannot read the size of super"
rsh 'dd if=/dev/block/by-name/super bs=1048576 count=1 2>/dev/null | base64' | tr -d '\r' | base64 -d > "$meta"
[ "$(stat -c %s "$meta")" = 1048576 ] || refuse "could not read the LP metadata of super"
python3 -I "$T/lpsuper.py" info "$meta"
seek=$(python3 -I "$T/lpsuper.py" bringup "$meta" --super-bytes "$super_bytes" --image-bytes "$(stat -c %s "$ROOTFS")") ||
	refuse "this unit's super layout has no safe place for the bring-up rootfs (see above)"
meta_sha=$(sha256sum < "$meta" | cut -d' ' -f1)
cid=$(rsh 'cat /sys/class/block/mmcblk0/device/cid' | tr -d '\r\n')
[[ $cid =~ ^[[:xdigit:]]{32}$ ]] || refuse "cannot establish the eMMC device identity"

bootstrap_rescue() {
	local sz want
	sz=$(stat -c %s "$RESCUEIMG"); want=$(sha256sum < "$RESCUEIMG" | cut -d' ' -f1)
	# Under Android we write recovery only, never super. Check the partition capacity too.
	rsh "[ \$(blockdev --getsize64 /dev/block/by-name/recovery) -ge $sz ]" || refuse "rescue image does not fit recovery"
	rsh "[ \$(blockdev --getsize64 /dev/block/by-name/recovery) -ge $(stat -c %s "$BOOTIMG") ]" || refuse "boot image does not fit recovery"
	# One writer under Android as well. /dev is a tmpfs, so a lock left by a dead installer clears at reboot.
	rsh "mkdir -m 700 $android_lock && printf '%s\\n' '$token' > $android_lock/owner" ||
		refuse "another installer is writing this handset (lock $android_lock); recovery was not written"
	android_locked=1
	adb push "$RESCUEIMG" "$staged" >/dev/null || refuse "could not upload the rescue image"
	# The readback drops the block device's cache first, so it reads what reached the eMMC.
	rsh "write() {
		[ \"\$(cat $android_lock/owner)\" = '$token' ] &&
		[ \$(sha256sum < $staged | cut -d' ' -f1) = $want ] &&
		dd if=$staged of=/dev/block/by-name/recovery bs=1048576 conv=notrunc,fsync 2>/dev/null &&
		blockdev --flushbufs /dev/block/by-name/recovery &&
		[ \$(head -c $sz /dev/block/by-name/recovery | sha256sum | cut -d' ' -f1) = $want ]
	}
	write; rc=\$?; rm -f $staged; exit \$rc" || refuse "rescue recovery write/readback failed"
	adb reboot recovery
	android_locked=0  # the reboot request clears /dev; the rescue lock below takes over
	"$CONTROL" wait 180 >/dev/null || refuse "rescue ramdisk did not become reachable"
	[ "$("$CONTROL" state)" = rescue ] || refuse "expected minimal rescue; another root booted"
	transport=rescue
}

rescue_guard='set -eu
[ -e /run/flip-rescue ]
[ ! -e /run/flip-root ]
[ ! -e /dev/socket/property_service ]
[ "$(readlink /proc/1/exe)" = /bin/busybox ]
for utility in base64 blockdev dd env head mktemp nc readlink setsid sha256sum stty timeout reboot2; do command -v "$utility" >/dev/null; done
case "$(awk '\''$2 == "/" {print $3}'\'' /proc/mounts)" in rootfs|ramfs|tmpfs) ;; *) exit 1 ;; esac'

bootstrap_rescue
rsh "$rescue_guard" || refuse "minimal RAM-root rescue checks failed; super was not written"
[ "$(rsh 'cat /sys/class/block/mmcblk0/device/cid' | tr -d '\r\n')" = "$cid" ] || refuse "a different handset answered after reboot"
rescue_part() {  # the one block device whose partition name is $1, by the kernel's own table
	local dev
	dev=$(rsh "for u in /sys/class/block/*/uevent; do if grep -q '^PARTNAME=$1\$' \"\$u\"; then echo /dev/\$(basename \"\${u%/uevent}\"); fi; done")
	[[ $dev =~ ^/dev/mmcblk[0-9]+p[0-9]+$ ]] || refuse "cannot identify exactly one $1 partition in rescue"
	echo "$dev"
}
device=$(rescue_part super)
[ "$(rsh "blockdev --getsize64 $device" | tr -d '\r\n')" = "$super_bytes" ] || refuse "super size changed after reboot"
rsh "$rescue_guard
mkdir -m 700 $state
printf '%s\\n' '$token' > $state/owner" || refuse "another installer owns the rescue writer"
locked=1

metadata_guard="$rescue_guard
[ \"\$(cat $state/owner)\" = '$token' ]
[ \"\$(head -c 1048576 $device | sha256sum | cut -d' ' -f1)\" = '$meta_sha' ] || { echo 'LP metadata of super changed since it was approved' >&2; exit 1; }"
rsh "$metadata_guard" || refuse "layout/ownership changed during rescue bootstrap; super was not written"

write_part() {  # $1=image $2=partition $3=seek MiB (rescue only)
	local img=$1 part=$2 seek=$3 sz want
	sz=$(stat -c %s "$img"); want=$(sha256sum < "$img" | cut -d' ' -f1)
	local target body encoded status hello
	hello=FLIP-STAGE1:$token:$part:$seek:$sz:$want
	if [ "$part" = super ]; then target=$device; else target=$(rescue_part "$part"); fi
	rsh "$metadata_guard
[ \$(blockdev --getsize64 $target) -ge $((seek * 1048576 + sz)) ]" || refuse "layout changed or image does not fit $part"
	# Bound the receiver before dd, so extra input can never reach another extent. Its deadline allows 1 MiB/s;
	# the host then waits for the fsync and readback at 2 MiB/s. Both stay far below the rescue's 20 min dead-man.
	local receive_s=$((120 + sz / 1048576)) verify_s=$((60 + sz / 2097152))
	body="#!/bin/sh
set -eu
set -o pipefail
awk '{print \$6}' /proc/\$\$/stat > $state/session
printf '%s\\n' \"\$\$\" > $state/receiver.pid
trap 'rc=\$?; printf \"%s\\n\" \"\$rc\" > $state/result.tmp; mv $state/result.tmp $state/result' EXIT
$metadata_guard
touch /tmp/alive
printf '%s\\n' '$hello' | timeout -k 2 $receive_s nc -l -p 5555 | head -c $sz | dd of=$target bs=1048576 seek=$seek conv=notrunc,fsync 2>/dev/null
sync
blockdev --flushbufs $target
got=\$(dd if=$target bs=1048576 skip=$((seek * 1048576)) count=$sz iflag=skip_bytes,count_bytes 2>/dev/null | sha256sum | cut -d' ' -f1)
[ \"\$got\" = '$want' ] || { echo 'WRITE-MISMATCH $part' >&2; exit 1; }
$metadata_guard
echo 'VERIFIED $part@${seek}MiB'"
	encoded=$(printf '%s\n' "$body" | base64 -w0)
	rsh "$metadata_guard
rm -f $state/result $state/result.tmp $state/session $state/receiver.pid
printf '%s' '$encoded' | base64 -d > $state/receive.sh
setsid env FLIP_STAGE1_OWNER='$token' sh -c 'exec sh $state/receive.sh > $state/receive.log 2>&1 &' </dev/null >/dev/null 2>&1" || refuse "could not start bounded rescue receiver"
	echo "writing $(basename "$img") ($sz bytes) in rescue"
	if ! FLIP_STAGE1_HELLO="$hello" python3 -I - "$img" <<'PY'
import os, socket, sys, time
deadline = time.monotonic() + 10
while True:
    try:
        client = socket.create_connection(("172.16.42.1", 5555), timeout=5)
        break
    except ConnectionRefusedError:
        if time.monotonic() >= deadline:
            raise
        time.sleep(.1)
with client, open(sys.argv[1], "rb") as image:
    expected = (os.environ["FLIP_STAGE1_HELLO"] + "\n").encode()
    hello = b""
    while not hello.endswith(b"\n") and len(hello) < 256:
        byte = client.recv(1)
        if not byte:
            raise RuntimeError("receiver closed before its transfer identity")
        hello += byte
    if hello != expected:
        raise RuntimeError("unexpected receiver transfer identity; no image sent")
    client.settimeout(120)
    while data := image.read(1 << 20):
        client.sendall(data)
    client.shutdown(socket.SHUT_WR)
    while client.recv(4096):
        pass
PY
	then
		rsh "tail -c 4096 $state/receive.log" >&2 || true
		refuse "transfer of $part to the rescue receiver failed; it was not verified"
	fi
	status=
	local verify_by=$((SECONDS + verify_s))
	while [ -z "$status" ]; do
		[ "$SECONDS" -lt "$verify_by" ] || refuse "rescue $part write was not verified within ${verify_s}s"
		status=$(rsh "touch /tmp/alive; cat $state/result 2>/dev/null || true") || refuse "lost rescue control while writing $part"
		[ -n "$status" ] || sleep 1
	done
	[ "$status" = 0 ] || { rsh "tail -c 4096 $state/receive.log" >&2 || true; refuse "rescue $part write not verified"; }
	rsh "$metadata_guard" || refuse "LP metadata changed during the write; inspect before any reboot"
	echo "VERIFIED $part@${seek}MiB"
}
write_part "$ROOTFS" super "$seek"
write_part "$BOOTIMG" recovery 0
rsh "$metadata_guard" || refuse "layout changed before reboot"
# Release the writer before reboot; never reboot from an EXIT/error trap.
rsh "[ \"\$(cat $state/owner)\" = '$token' ] && rm -rf $state" || refuse "cannot release rescue writer"
locked=0
echo "rebooting to recovery"
reboot_requested=1
if ! rsh "setsid sh -c '(sleep 3; exec reboot2 recovery) &' </dev/null >/dev/null 2>&1"; then
	echo 'Reboot acknowledgement was lost; checking the expected root before reporting success.' >&2
fi
boot_deadline=$((SECONDS + 180))
while [ "$SECONDS" -lt "$boot_deadline" ]; do
	if [ "$(timeout 12 "$CONTROL" state 2>/dev/null)" = debian ]; then
		arrival=$(timeout 12 "$CONTROL" ssh 'cat /sys/class/block/mmcblk0/device/cid; cat /run/flip-root' | tr -d '\r') || refuse "cannot verify the arrived root"
		[ "$arrival" = "$cid"$'\nlegacy' ] || refuse "unexpected handset or root after reboot; do not run stage 2"
		echo 'VERIFIED bring-up root (legacy) on the same handset'
		exit 0
	fi
	sleep 2
done
refuse "bring-up root did not become reachable"
