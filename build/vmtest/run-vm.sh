#!/bin/bash
# Boot the phone's ramdisk + Debian images in qemu-system-arm (virt machine) to
# exercise the boot logic without the phone: root selection, attempt counter,
# watchdogs, golden/rescue fallback, sysvinit + flip services, ssh.
#
#   build/vmtest/run-vm.sh [--fresh] [extra kernel cmdline...]
#     --fresh   recreate disk.img (state counter reset, fresh roots)
#   FLIP_VM_WORK=DIR       ramdisk and disk in DIR instead of build/vmtest
#   FLIP_VM_LAYOUT=stage1  the disk as stage 1 leaves the phone: stock (unlabelled ext4) cache, empty boot, recovery
#                          and userdata, super empty but for out/rootfs-432m.ext4 in its last 436 MiB
#   FLIP_VM_SSH_PORT=N     host port of the guest's ssh (default 2222); telnet is on N+101
# ssh: ssh -p 2222 root@127.0.0.1 (key) ; serial console log: vmtest/serial.log
# The guest's network is 172.16.42.0/24 with the host at 172.16.42.2, like USB.
set -euo pipefail
V=$(cd "$(dirname "$0")" && pwd); B=$V/..
W=$(realpath "${FLIP_VM_WORK:-$V}"); SSH_PORT=${FLIP_VM_SSH_PORT:-2222}
cd "$V"

# ---- kernel + modules from the Debian armmp package -------------------------
deb=$(ls dl/linux-image-*-armmp_*.deb 2>/dev/null | head -1)
[ -n "$deb" ] || { echo "no kernel .deb in $V/dl"; exit 1; }
if [ ! -d kpkg ]; then
	mkdir kpkg && dpkg-deb -x "$deb" kpkg
fi
KVER=$(ls kpkg/usr/lib/modules | head -1)
KERNEL=$V/$(ls kpkg/boot/vmlinuz-* | head -1)
MD=$V/kpkg/usr/lib/modules/$KVER
if [ ! -f "$MD/modules.dep" ]; then        # the .deb ships without depmod output
	[ -e kpkg/lib ] || ln -s usr/lib kpkg/lib
	depmod -b "$V/kpkg" "$KVER"
fi

# module closure for disk/net/ext4 (modules.dep paths are relative to $MD)
want="virtio_mmio virtio_blk virtio_net crc32c_generic ext4 loop"   # loop: the legacy root
order=()
add() {   # add MODULE-PATH and its deps (deps first)
	local p=$1
	for o in "${order[@]:-}"; do [ "$o" = "$p" ] && return; done
	local deps
	deps=$(grep "^$p:" "$MD/modules.dep" | cut -d: -f2)
	for d in $deps; do add "$d"; done
	order+=("$p")
}
for m in $want; do
	p=$(grep -E "/$m\.ko(\.[a-z]+)?:" "$MD/modules.dep" | cut -d: -f1 | head -1)
	[ -n "$p" ] && add "$p" || echo "($m built in)"
done

# ---- test ramdisk: the real one + /test --------------------------------------
"$B/mkboot.sh" >/dev/null                 # refresh out/rd from initramfs/init
cd "$W"
rm -rf rd && cp -a "$B/out/rd" rd
mkdir -p rd/test/modules
: > rd/test/modules/order
for p in "${order[@]:-}"; do
	[ -n "$p" ] || continue
	f=$(basename "$p"); base=${f%%.ko*}.ko
	case "$f" in
	*.xz) xz -dc "$MD/$p" > rd/test/modules/$base ;;
	*.zst) zstd -qdc "$MD/$p" > rd/test/modules/$base ;;
	*.gz) gzip -dc "$MD/$p" > rd/test/modules/$base ;;
	*) cp "$MD/$p" rd/test/modules/$base ;;
	esac
	echo "$base" >> rd/test/modules/order
done
cat > rd/test/udhcpc.script <<'EOF'
#!/bin/sh
[ "$1" = bound ] || [ "$1" = renew ] || exit 0
ip addr add "$ip/${mask:-24}" dev "$interface"
[ -n "$router" ] && ip route add default via ${router%% *}
exit 0
EOF
chmod +x rd/test/udhcpc.script
(cd rd && find . | sort | cpio -o -H newc --owner=0:0 --quiet | gzip -9) > initrd.gz

# ---- disk: GPT cache / super / userdata, like the phone ------------------------
if [ ! -f disk.img ] || [ "${1:-}" = --fresh ]; then
	[ "${1:-}" = --fresh ] && shift
	rm -f disk.img
	off() { sgdisk -i "$1" disk.img | sed -n 's/^First sector: \([0-9]*\).*/\1/p'; }
	if [ "${FLIP_VM_LAYOUT:-}" = stage1 ]; then
		truncate -s 3400M disk.img
		sgdisk -n 1:2048:+128M -c 1:cache -n 2:0:+24M -c 2:boot -n 3:0:+24M -c 3:recovery \
			-n 4:0:+2048M -c 4:super -n 5:0:+1100M -c 5:userdata disk.img >/dev/null
		mkfs.ext4 -q -F -O ^orphan_file,^metadata_csum_seed state.ext4 128M
		slot=$(sed -n 's/^BRINGUP_SLOT_MIB=//p' "$B/initramfs/init")     # where the ramdisk looks for it
		dd if="$B/out/rootfs-432m.ext4" of=disk.img bs=512 seek=$(($(off 4) + (2048 - slot) * 2048)) conv=notrunc status=none
	else
		truncate -s 2400M disk.img
		sgdisk -n 1:2048:+128M -c 1:cache -n 2:0:+1100M -c 2:super -n 3:0:+1100M -c 3:userdata disk.img >/dev/null
		mkfs.ext4 -q -F -L flip-state -O ^orphan_file,^metadata_csum_seed state.ext4 128M
		debugfs -w -R "mkdir logs" state.ext4 >/dev/null 2>&1
		printf '' > /tmp/flipvm-devmode; debugfs -w -R "write /tmp/flipvm-devmode devmode" state.ext4 >/dev/null 2>&1
		dd if="$B/out/rootfs-1g.ext4" of=disk.img bs=512 seek="$(off 2)" conv=notrunc status=none
		dd if="$B/out/rootfs-1g.ext4" of=disk.img bs=512 seek="$(off 3)" conv=notrunc status=none
	fi
	dd if=state.ext4 of=disk.img bs=512 seek="$(off 1)" conv=notrunc status=none
	rm -f state.ext4
fi

echo "kernel $KVER, modules: ${order[*]:-none}"
exec qemu-system-arm -M virt -cpu cortex-a15 -smp 2 -m 1024 -nographic \
	-kernel "$KERNEL" -initrd initrd.gz \
	-append "console=ttyAMA0 panic=5 ${*:-}" \
	-drive if=none,file=disk.img,format=raw,id=d0 -device virtio-blk-device,drive=d0 \
	-netdev user,id=n0,net=172.16.42.0/24,host=172.16.42.2,dhcpstart=172.16.42.1,hostfwd=tcp:127.0.0.1:$SSH_PORT-:22,hostfwd=tcp:127.0.0.1:$((SSH_PORT + 101))-:23 \
	-device virtio-net-device,netdev=n0 \
	-serial mon:stdio
