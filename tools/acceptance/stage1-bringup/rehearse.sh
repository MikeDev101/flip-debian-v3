#!/bin/bash
# Stage-1 rehearsal without a phone. Boots the bring-up root (build/out/rootfs-432m.ext4) from where stage 1 leaves
# it (build/vmtest/run-vm.sh, FLIP_VM_LAYOUT=stage1: the last 436 MiB of a 2 GiB super, the stock ext4 cache, empty
# boot/recovery/userdata), runs the real tools/install-stage2.sh against it and requires the main root to come up.
# Only the transport is substituted: tools/flip-lib.sh with the guest's ssh on 127.0.0.1:PORT instead of USB, so
# nothing here can reach a phone.
#   tools/acceptance/stage1-bringup/rehearse.sh KEY OUTDIR
#     KEY     private key whose public half the image was built with (FLIP_ROOT_AUTHORIZED_KEYS)
#     OUTDIR  serial console and transcript of the run
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 KEY OUTDIR" >&2; exit 2; }
R=$(cd "$(dirname "$0")/../../.." && pwd)
KEY=$(realpath "$1"); OUT=$(realpath -m "$2"); PORT=${FLIP_VM_SSH_PORT:-2522}
! ss -Hltn "sport = :$PORT" | grep -q . || { echo "port $PORT is in use" >&2; exit 1; }
mkdir -p "$OUT"
W=$(mktemp -d -p "${FLIP_REHEARSAL_TMP:-/var/tmp}" flip-stage1.XXXXXX)
qemu=; passed=
trap 'rc=$?; [ -n "$passed" ] || echo "FAIL (exit $rc): see $OUT"; [ -z "$qemu" ] || kill "$qemu" 2>/dev/null
	wait 2>/dev/null; rm -rf "$W"' EXIT
mkdir -p "$W/tools" "$W/build"
ln -s "$R/build/out" "$W/build/out"
cp "$R/tools/install-stage2.sh" "$R/tools/flip" "$W/tools/"
cat > "$W/tools/flip-lib.sh" <<LIB
. "$R/tools/flip-lib.sh"
FLIP_IP=127.0.0.1
FLIP_SSH_OPTS=("\${FLIP_SSH_OPTS[@]/BindAddress=*/BindAddress=127.0.0.1}" -p $PORT -i "$KEY" -o IdentitiesOnly=yes)
flip_net_up() { :; }
flip_link() { :; }
flip_state() { if flip_ssh true 2>/dev/null; then echo debian; else echo absent; fi; }
LIB
F=$W/tools/flip
step() { echo "== $(date +%T) $*"; }
check() {  # WHAT EXPECTED COMMAND...
	local what=$1 want=$2 got; shift 2
	got=$("$@") || true
	[ "$got" = "$want" ] || { echo "FAIL $what: got '$got', want '$want'"; exit 1; }
	echo "ok   $what: $got"
}
exec > >(tee "$OUT/transcript.log") 2>&1
step "boot the bring-up root (serial: $OUT/serial.log)"
FLIP_VM_WORK=$W FLIP_VM_LAYOUT=stage1 FLIP_VM_SSH_PORT=$PORT "$R/build/vmtest/run-vm.sh" --fresh </dev/null \
	> "$OUT/serial.log" 2>&1 &
qemu=$!
"$F" wait 600 >/dev/null || { echo "FAIL bring-up root not reachable over ssh"; exit 1; }
check "root the ramdisk chose" legacy "$F" ssh 'cat /run/flip-root'
check "root device" /dev/loop7 "$F" ssh "findmnt -no SOURCE /"
check "root offset in super (MiB)" 1612 "$F" ssh 'echo $(($(cat /sys/block/loop7/loop/offset) / 1048576))'
check "boot committed by flip-bootok" yes "$F" ssh 'i=0; while [ ! -e /run/flip-committed ] && [ $i -lt 60 ]; do
	sleep 1; i=$((i + 1)); done; [ -e /run/flip-committed ] && echo yes'
check "phone services absent" "" "$F" ssh 'ls /opt/android /etc/init.d/flip-radio /usr/local/bin/flip-ui 2>/dev/null'
check "UI session not respawning" "#FT:235:respawn:/usr/local/bin/flip-session" "$F" ssh 'grep FT: /etc/inittab'
check "dpkg consistent" "" "$F" ssh 'dpkg --audit'
"$F" ssh 'df -h /; free -m; ps -eo comm= | sort | uniq | tr "\n" " "; echo'
step "stage 2 (the real tools/install-stage2.sh)"
"$W/tools/install-stage2.sh"
check "root after stage 2" main "$F" ssh 'cat /run/flip-root'
check "golden root label on super" flip-golden "$F" ssh 'e2label "$(findfs PARTLABEL=super)"'
check "state partition" flip-state "$F" ssh 'e2label "$(findfs PARTLABEL=cache)"'
check "/run as the boot ramdisk mounts it" "1775 root flip-run" "$F" ssh 'stat -c "%a %U %G" /run'
passed=1; step "PASS"
