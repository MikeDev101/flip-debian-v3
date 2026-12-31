#!/bin/bash
# The container's half of test-rootfs-boot.sh.
set -euo pipefail
USERDATA_BYTES=12394135552
PARTITION=$((USERDATA_BYTES / 512)) FIRST=4096      # userdata in sectors; where the emulated phone has it
mkdir -p /t/rd/bin /t/rd/mod; cd /t
kernel=$(ls /boot/vmlinuz-*); release=${kernel#/boot/vmlinuz-}

# The phone's internal storage: a disk whose partition 45, "userdata", has the phone's exact size. QEMU's memory card
# wants a power of two. The other 45 partitions are only as big as they must be.
truncate -s 16G disk
{ printf 'label: gpt\nsector-size: 512\n'
  for n in $(seq 44); do echo "$n: start=$((n * 2 + 2046)), size=2, name=other$n"; done
  echo "45: start=$FIRST, size=$PARTITION, name=userdata"
  echo "46: start=$((FIRST + PARTITION)), size=2, name=other46"; } | sfdisk -q --force disk 2>sfdisk.log ||
	{ cat sfdisk.log; exit 1; }
userdata="disk?offset=$((FIRST * 512))"
install_image() {   # as flash-rootfs.sh writes it: the image at the start of the partition, the rest as it was
	cp --sparse=always /image.ext4 image
	# The key goes into the copy without mounting it
	printf 'mkdir /root/.ssh\nrm /root/.ssh/authorized_keys\nwrite key.pub /root/.ssh/authorized_keys\nset_inode_field /root/.ssh/authorized_keys mode 0100600\nset_inode_field /root/.ssh/authorized_keys uid 0\nset_inode_field /root/.ssh/authorized_keys gid 0\nset_inode_field /root/.ssh mode 040700\n' > edit
	debugfs -w -f edit image >/dev/null 2>&1
	before=$(dumpe2fs -h image 2>/dev/null | sed -n 's/^Block count: *//p')
	dd if=image of=disk bs=1M oflag=seek_bytes seek=$((FIRST * 512)) conv=notrunc,sparse status=none
	rm image
}
ssh-keygen -q -t ed25519 -N '' -f key

# The boot image's own two ramdisks, as the phone's kernel has them, behind one that loads the emulated hardware's
# drivers (built into the phone's kernel): from there on /init is the phone's, with its checks of the internal storage.
n=100
for wanted in sdhci_pci mmc_block ext4 virtio_mmio virtio_pci virtio_net virtio_gpu i6300esb \
		libcomposite usb_f_acm usb_f_ncm usb_f_mass_storage dummy_hcd nf_tables nft_ct; do
	modprobe -S "$release" --show-depends $wanted | awk '$1 == "insmod" { print $2 }'
done | awk '!seen[$0]++' > modules
while read -r module; do
	n=$((n + 1))
	case $module in *.xz) xz -dc "$module" > "rd/mod/$n.ko" ;; *) cp "$module" "rd/mod/$n.ko" ;; esac
done < modules
cat > rd/emulator <<'I'
#!/bin/busybox sh
for m in /mod/*.ko; do /bin/busybox insmod $m || echo "emulator: $m did not load"; done
exec /init
I
chmod +x rd/emulator
{ cat /boot-image/kernel.cpio; (cd rd && find emulator mod | cpio -o -H newc --quiet); cat /boot-image/ramdisk.cpio; } | gzip -1 > rd.gz

start() {   # LOG: start the machine
	qemu-system-aarch64 -M virt -cpu cortex-a53 -smp "$(nproc | awk '{ print $1 > 4 ? 4 : $1 }')" -accel tcg,thread=multi -m 1024 -nographic \
		-kernel "$kernel" -initrd rd.gz -append "console=ttyAMA0 ignore_loglevel panic=-1 rdinit=/emulator vortex.arm64_emmc=1" -no-reboot \
		-device sdhci-pci -drive file=disk,format=raw,if=none,id=internal -device sd-card,drive=internal \
		-device virtio-gpu-pci,xres=240,yres=320 -device i6300esb -monitor unix:monitor,server,nowait \
		-netdev user,id=n,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-net-pci,netdev=n < /dev/null > "$1" 2>&1 &
	machine=$!
}
boot() {   # LOG: start it and wait for SSH
	start "$1"
	for _ in $(seq 100); do
		kill -0 $machine 2>/dev/null || break
		guest true 2>/dev/null && return 0
		! grep -q 'VORTEX_HANDOFF: Debian handoff failed' "$1" || { echo "the recovery refused the root filesystem"; break; }
		sleep 3
	done
	tail -80 "$1"; echo "FAIL: no SSH"; exit 1
}
guest() { ssh -q -i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 root@127.0.0.1 "$@"; }
halt() { guest systemctl poweroff || true; wait $machine || true; }
failures=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1: $2"; else echo "FAIL $1: $2 (expected $3)"; failures=$((failures + 1)); fi; }

# Before the installation: a phone whose userdata is not ours (Android's, here blank) goes to the recovery, untouched
untouched=$(stat -c %Y.%b disk); sleep 1
start recovery.log
for _ in $(seq 60); do grep -q 'entering unified native recovery' recovery.log && break; sleep 3; done
sleep 5; kill $machine; wait $machine 2>/dev/null || true
check "no Debian on the phone: the recovery" "$(grep -c 'VORTEX_HANDOFF: Debian handoff failed; entering unified native recovery' recovery.log)" 1
[ "$failures" = 0 ] || tail -60 recovery.log
check "and nothing written to the storage" "$(stat -c %Y.%b disk)" "$untouched"

install_image
boot first.log
check "started by the boot image's own hand-over" "$(grep -oE 'VORTEX_HANDOFF: (EXTRD_MARKER=[A-Z0-9_]+|Validating Debian root read-only|Mounting validated Debian root|Starting native Debian systemd)' first.log | wc -l)" 4
check "only Debian's partition is writable" "$(guest 'for d in /dev/mmcblk0p*; do [ "$(blockdev --getro $d)" = 1 ] || echo ${d##*/}; done' | xargs)" mmcblk0p45
guest 'timeout 120 systemctl is-system-running --wait' || true
check architecture "$(guest 'dpkg --print-architecture; uname -m' | xargs)" "arm64 aarch64"
guest 'systemctl --failed --no-legend --plain; systemctl show -p Result,NRestarts flip-ui.service; journalctl -b -u flip-ui --no-pager -n 8; df -h /; free -m | head -2; journalctl -b -u systemd-growfs-root --no-pager -o cat'
# The interface needs the phone's displays, so here it is the one service that cannot start
check "failed services" "$(guest "systemctl --failed --no-legend --plain | awk '{print \$1}' | grep -v flip-ui.service | xargs")" ""
check "file system blocks" "$(guest "stat -f -c '%b %S' / >/dev/null; dumpe2fs -h /dev/mmcblk0p45 2>/dev/null | sed -n 's/^Block count: *//p'")" $((USERDATA_BYTES / 4096))
echo "     (the image had $before blocks)"
check "host keys" "$(guest 'ls /etc/ssh/ssh_host_ed25519_key | wc -l')" 1
check "root password" "$(guest "passwd -S root | cut -d' ' -f2")" L
check "suspend" "$(guest 'systemctl is-enabled suspend.target || true')" masked
check "extra modules off" "$(guest "lsmod | grep -cE 'mtk_|wlan_gen2|vortex_|wwan' || true")" 0
check "radio service without the phone" "$(guest 'systemctl is-enabled vortex-radios; systemctl show -P ConditionResult vortex-radios' | xargs)" "enabled no"
# The phone's modules cannot load into this kernel, but everything they need must be there, in our release
check "Bluetooth's modules" "$(guest 'release=$(ls /usr/lib/modules); modprobe -S "$release" --show-depends vortex_btstp | grep -oE "(mtk_btif_drv|mtk_stp_wmt_soc|bluetooth|vortex_btstp)\.ko" | sort -u' | xargs)" "bluetooth.ko mtk_btif_drv.ko mtk_stp_wmt_soc.ko vortex_btstp.ko"
check "modules of ours that could load alone" "$(guest 'for m in $(find /usr/lib/modules/*/extra -name "*.ko"); do n=$(basename "$m" .ko | tr - _); grep -qx "blacklist $n" /etc/modprobe.d/vortex-extra.conf || echo "$n"; done')" ""
check "modem driver: module, support module, power-on only on request" "$(guest 'release=$(ls /usr/lib/modules); modprobe -S "$release" --show-depends vortex_ccci | grep -oE "vortex_ccci\.ko" | xargs; modinfo -k "$release" -p vortex_ccci | grep -c "^autostart:.*(default off)"; grep -rl vortex_ccci /etc/modules /etc/modules-load.d /usr/lib/modules-load.d /etc/systemd 2>/dev/null | wc -l' | xargs)" "vortex_ccci.ko 1 0"
check "no charging test tools, nothing that turns charging off" "$(guest 'find / -xdev -name "vortex-charge*" | wc -l; grep -rlE "charge_auto|charge_kill" /etc /usr/local /usr/lib/systemd /usr/lib/udev 2>/dev/null | wc -l' | xargs)" "0 0"
check "firewall for shared connections" "$(guest "systemctl is-active nftables; nft list set inet vortex_share shared | grep -oE '\"[a-z0-9]+\"' | tr -d '\"' | sort; stat -c '%a %U %G' /run/flip-device" | xargs)" "active ap0 btnap0 usb0 2775 root flip-ui"
check "Wi-Fi by DMA" "$(guest 'cd /usr/lib/modules/*/extra; find . -name wlan_gen2.ko -exec modinfo -p {} + | grep -c ^dma:')" 1
check "background Bluetooth scans" "$(guest 'timeout 5 /usr/libexec/bluetooth/bluetoothd -n -d 2>&1 | grep -oE "Scan(Interval|Window)AutoConnect[^0-9]*[0-9]+" | grep -oE "[0-9]+$"' | xargs)" "8192 819"
check "hookd" "$(guest 'systemctl is-active flip-hookd')" active
check "NetworkManager with wpa_supplicant" "$(guest 'systemctl is-active NetworkManager; busctl --activatable | grep -c fi.w1.wpa_supplicant1' | xargs)" "active 1"
check "32-bit adbd loads" "$(guest '/lib/ld-linux-armhf.so.3 --library-path /opt/vortex-adbd/lib --verify /opt/vortex-adbd/adbd && /lib/ld-linux-armhf.so.3 --library-path /opt/vortex-adbd/lib --list /opt/vortex-adbd/adbd | grep -c "not found" || true')" 0
check "message store as the interface" "$(guest 'runuser -u flip-ui -- env PATH=/usr/local/sbin:/usr/bin:/bin flip-message threads-ui >/dev/null 2>/tmp/e; echo $?; head -3 /tmp/e' | xargs)" 0
check "call log as the interface" "$(guest 'runuser -u flip-ui -- env PATH=/usr/local/sbin:/usr/bin:/bin flip-call-log list-ui >/dev/null 2>/tmp/e; echo $?; head -3 /tmp/e' | xargs)" 0
check "settings facts" "$(guest 'flip-settings-info | grep -c "^os_version"')" 1
check "Settings names the image's release" "$(guest 'name=$(sed -n "s/^release=//p" /etc/vortex-image); [ -n "$name" ] && flip-settings-info | grep -cxF "$(printf "release\t%s" "$name")"')" 1
# The interface on the emulated screen, at the place where it looks for the phone's inner one
guest 'systemctl stop flip-ui; systemctl reset-failed flip-ui; mkdir -p /dev/dri/by-path; ln -s ../card0 /dev/dri/by-path/platform-1400b000.display-dma-card; systemctl start flip-ui; sleep 40' || true
check "the interface runs" "$(guest 'systemctl is-active flip-ui; systemctl show -P NRestarts flip-ui' | xargs)" "active 0"
guest 'journalctl -b -u flip-ui --no-pager -n 6 -o cat; ls -l /dev/dri'
python3 - <<'P' || true
import socket, time
s = socket.socket(socket.AF_UNIX); s.connect("monitor"); time.sleep(1); s.recv(4096)
s.sendall(b"screendump screen.ppm\n"); time.sleep(3)
P
check "and draws its first screen" "$(python3 - <<'P'
import os, struct, zlib
data = open("screen.ppm", "rb").read()
size = data.split(b"\n", 3)
pixels = size[3]
if os.path.isdir("/results"):
    chunk = lambda name, body: struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
    rows = b"".join(b"\0" + pixels[y * 720:y * 720 + 720] for y in range(320))
    open("/results/first-screen.png", "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 240, 320, 8, 2, 0, 0, 0))
                                                  + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
print(size[1].decode(), "drawn" if len({pixels[i:i + 3] for i in range(0, len(pixels), 3)}) > 8 else "blank")
P
)" "240 320 drawn"
identity=$(guest 'cat /etc/machine-id /etc/ssh/ssh_host_ed25519_key.pub; touch /var/lib/kept' | sha256sum)
halt
boot second.log
check "identity after a restart" "$(guest 'cat /etc/machine-id /etc/ssh/ssh_host_ed25519_key.pub' | sha256sum)" "$identity"
check "data after a restart" "$(guest 'ls /var/lib/kept')" /var/lib/kept
halt
check "file system after two boots" "$(e2fsck -fn "$userdata" >/dev/null 2>&1; echo $?)" 0
[ "$failures" = 0 ] || { echo "FAIL: $failures checks"; exit 1; }
echo "PASS: the root filesystem boots in the emulator"
