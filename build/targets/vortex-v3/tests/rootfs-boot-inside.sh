#!/bin/bash
# The container's half of test-rootfs-boot.sh.
set -euo pipefail
USERDATA_BYTES=12394135552
mkdir -p /t/rd/bin /t/rd/mod; cd /t
kernel=$(ls /boot/vmlinuz-*); release=${kernel#/boot/vmlinuz-}
cp --sparse=always /image.ext4 disk; truncate -s "$USERDATA_BYTES" disk
ssh-keygen -q -t ed25519 -N '' -f key
# The key goes into the copy without mounting it
printf 'mkdir /root/.ssh\nrm /root/.ssh/authorized_keys\nwrite key.pub /root/.ssh/authorized_keys\nset_inode_field /root/.ssh/authorized_keys mode 0100600\nset_inode_field /root/.ssh/authorized_keys uid 0\nset_inode_field /root/.ssh/authorized_keys gid 0\nset_inode_field /root/.ssh mode 040700\n' > edit
debugfs -w -f edit disk >/dev/null 2>&1
before=$(dumpe2fs -h disk 2>/dev/null | sed -n 's/^Block count: *//p')

# An initramfs that hands over as the phone's does (initramfs/vortex-arm64-emmc): the same checks and mount options
cp "$(dpkg -L busybox-static:arm64 | grep -m1 '/busybox$')" rd/bin/busybox
for module in $(modprobe -S "$release" --show-depends virtio_blk; modprobe -S "$release" --show-depends virtio_mmio;
		modprobe -S "$release" --show-depends virtio_pci; modprobe -S "$release" --show-depends virtio_net;
		modprobe -S "$release" --show-depends ext4); do
	case $module in /*.ko*) echo "$module" ;; esac
done | awk '!seen[$0]++' > modules
n=100; while read -r module; do
	n=$((n + 1))
	case $module in *.xz) xz -dc "$module" > "rd/mod/$n.ko" ;; *) cp "$module" "rd/mod/$n.ko" ;; esac
done < modules
cat > rd/init <<'I'
#!/bin/busybox sh
BB=/bin/busybox
$BB mkdir -p /proc /sys /dev /newroot
$BB mount -t proc proc /proc; $BB mount -t sysfs sysfs /sys; $BB mount -t devtmpfs devtmpfs /dev
for m in /mod/*.ko; do $BB insmod $m; done
$BB sleep 1
$BB ln -s vda /dev/mmcblk0p45
$BB mount -t ext4 -o ro,noload /dev/vda /newroot || $BB poweroff -f
[ "$($BB cat /newroot/.vortex-emmc-root)" = vortex-v3-emmc-root-v1 ] && [ -x /newroot/sbin/init ] &&
	$BB chroot /newroot /bin/true || { echo HANDOFF-REFUSED; $BB poweroff -f; }
$BB umount /newroot
$BB mount -t ext4 -o rw,noatime,errors=remount-ro /dev/vda /newroot
$BB mount -t tmpfs tmpfs /newroot/run
$BB mount --move /sys /newroot/sys; $BB mount --move /proc /newroot/proc; $BB mount --move /dev /newroot/dev
exec $BB switch_root /newroot /sbin/init --unit=multi-user.target
I
chmod +x rd/init; (cd rd && find . | cpio -o -H newc --quiet) | gzip > rd.gz

boot() {   # LOG: start the machine and wait for SSH
	qemu-system-aarch64 -M virt -cpu cortex-a53 -smp 2 -m 1024 -nographic -kernel "$kernel" -initrd rd.gz \
		-append "console=ttyAMA0 panic=-1" -no-reboot -drive file=disk,format=raw,if=virtio \
		-netdev user,id=n,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-net-pci,netdev=n < /dev/null > "$1" 2>&1 &
	machine=$!
	for _ in $(seq 100); do
		kill -0 $machine 2>/dev/null || break
		guest true 2>/dev/null && return 0
		sleep 3
	done
	tail -60 "$1"; echo "FAIL: no SSH"; exit 1
}
guest() { ssh -q -i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 root@127.0.0.1 "$@"; }
halt() { guest systemctl poweroff || true; wait $machine || true; }
failures=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1: $2"; else echo "FAIL $1: $2 (expected $3)"; failures=$((failures + 1)); fi; }

boot first.log
guest 'timeout 120 systemctl is-system-running --wait' || true
check architecture "$(guest 'dpkg --print-architecture; uname -m' | xargs)" "arm64 aarch64"
guest 'systemctl --failed --no-legend --plain; systemctl show -p Result,NRestarts flip-ui.service; journalctl -b -u flip-ui --no-pager -n 8; df -h /; free -m | head -2; journalctl -b -u systemd-growfs-root --no-pager -o cat'
# The interface needs the phone's displays, so here it is the one service that cannot start
check "failed services" "$(guest "systemctl --failed --no-legend --plain | awk '{print \$1}' | grep -v flip-ui.service | xargs")" ""
check "file system blocks" "$(guest "stat -f -c '%b %S' / >/dev/null; dumpe2fs -h /dev/vda 2>/dev/null | sed -n 's/^Block count: *//p'")" $((USERDATA_BYTES / 4096))
echo "     (the image had $before blocks)"
check "host keys" "$(guest 'ls /etc/ssh/ssh_host_ed25519_key | wc -l')" 1
check "root password" "$(guest "passwd -S root | cut -d' ' -f2")" L
check "suspend" "$(guest 'systemctl is-enabled suspend.target || true')" masked
check "extra modules off" "$(guest "lsmod | grep -cE 'mtk_|wlan_gen2|vortex_|wwan' || true")" 0
check "radio service without the phone" "$(guest 'systemctl is-enabled vortex-radios; systemctl show -P ConditionResult vortex-radios' | xargs)" "enabled no"
# The phone's modules cannot load into this kernel, but everything they need must be there, in our release
check "Bluetooth's modules" "$(guest 'release=$(ls /usr/lib/modules); modprobe -S "$release" --show-depends vortex_btstp | grep -oE "(mtk_btif_drv|mtk_stp_wmt_soc|bluetooth|vortex_btstp)\.ko" | sort -u' | xargs)" "bluetooth.ko mtk_btif_drv.ko mtk_stp_wmt_soc.ko vortex_btstp.ko"
check "modules of ours that could load alone" "$(guest 'for m in $(find /usr/lib/modules/*/extra -name "*.ko"); do n=$(basename "$m" .ko | tr - _); grep -qx "blacklist $n" /etc/modprobe.d/vortex-extra.conf || echo "$n"; done')" ""
check "modem driver: module, support module, power-on only on request" "$(guest 'release=$(ls /usr/lib/modules); modprobe -S "$release" --show-depends vortex_ccci | grep -oE "(wwan|vortex_ccci)\.ko" | xargs; modinfo -k "$release" -p vortex_ccci | grep -c "^autostart:.*(default off)"; grep -rl vortex_ccci /etc/modules /etc/modules-load.d /usr/lib/modules-load.d /etc/systemd 2>/dev/null | wc -l' | xargs)" "wwan.ko vortex_ccci.ko 1 0"
check "no charging test tools, nothing that turns charging off" "$(guest 'find / -xdev -name "vortex-charge*" | wc -l; grep -rlE "charge_auto|charge_kill" /etc /usr/local /usr/lib/systemd /usr/lib/udev 2>/dev/null | wc -l' | xargs)" "0 0"
check "firewall for shared connections" "$(guest "systemctl is-active nftables; nft list set inet vortex_share shared | grep -oE 'ap0|usb0'; stat -c '%a %U %G' /run/flip-device" | xargs)" "active ap0 usb0 2775 root flip-ui"
check "Wi-Fi by DMA, keypad light" "$(guest 'cd /usr/lib/modules/*/extra; find . -name wlan_gen2.ko -exec modinfo -p {} + | grep -c ^dma:; find . -name vortex-keypad-heartbeat.ko | wc -l' | xargs)" "1 1"
check "background Bluetooth scans" "$(guest 'timeout 5 /usr/libexec/bluetooth/bluetoothd -n -d 2>&1 | grep -oE "Scan(Interval|Window)(AutoConnect|AdvMonitor)[^0-9]*[0-9]+" | grep -oE "[0-9]+$"' | xargs)" "8192 819 8192 819"
check "hookd" "$(guest 'systemctl is-active flip-hookd')" active
check "NetworkManager with wpa_supplicant" "$(guest 'systemctl is-active NetworkManager; busctl --activatable | grep -c fi.w1.wpa_supplicant1' | xargs)" "active 1"
check "32-bit adbd loads" "$(guest '/lib/ld-linux-armhf.so.3 --library-path /opt/vortex-adbd/lib --verify /opt/vortex-adbd/adbd && /lib/ld-linux-armhf.so.3 --library-path /opt/vortex-adbd/lib --list /opt/vortex-adbd/adbd | grep -c "not found" || true')" 0
check "message store as the interface" "$(guest 'runuser -u flip-ui -- env PATH=/usr/local/sbin:/usr/bin:/bin flip-message threads-ui >/dev/null 2>/tmp/e; echo $?; head -3 /tmp/e' | xargs)" 0
check "call log as the interface" "$(guest 'runuser -u flip-ui -- env PATH=/usr/local/sbin:/usr/bin:/bin flip-call-log list-ui >/dev/null 2>/tmp/e; echo $?; head -3 /tmp/e' | xargs)" 0
check "settings facts" "$(guest 'flip-settings-info | grep -c "^os_version"')" 1
identity=$(guest 'cat /etc/machine-id /etc/ssh/ssh_host_ed25519_key.pub; touch /var/lib/kept' | sha256sum)
halt
boot second.log
check "identity after a restart" "$(guest 'cat /etc/machine-id /etc/ssh/ssh_host_ed25519_key.pub' | sha256sum)" "$identity"
check "data after a restart" "$(guest 'ls /var/lib/kept')" /var/lib/kept
halt
check "file system after two boots" "$(e2fsck -fn disk >/dev/null 2>&1; echo $?)" 0
[ "$failures" = 0 ] || { echo "FAIL: $failures checks"; exit 1; }
echo "PASS: the root filesystem boots in the emulator"
