#!/bin/bash
# The container's half of test-adb-gadget.sh.
set -euo pipefail
mkdir -p /t/rd/{bin,mod,lib,usr/local/sbin,opt/vortex-adbd}; cd /t
kernel=$(ls /boot/vmlinuz-*); release=${kernel#/boot/vmlinuz-}
for name in gadget probe; do aarch64-linux-gnu-gcc -static -Os -s -Wall -Wextra -Werror -o rd/bin/$name /$name.c; done
cp "$(dpkg -L busybox-static:arm64 | grep -m1 '/busybox$')" rd/bin/busybox
apt-get install -y -qq mtp-tools:arm64 >/dev/null 2>&1
bash /umtprd/build.sh /t/umtprd-source rd/usr/local/sbin >/t/umtprd.log 2>&1 || { cat /t/umtprd.log; exit 1; }; mkdir -p rd/etc/umtprd; cp /umtprd.conf rd/etc/umtprd/
cp /flip-usb rd/bin/; printf '#!/bin/sh\n' > rd/bin/flock; chmod +x rd/bin/flock	# not in this busybox; one change at a time here
# Debian's MTP client and what it loads
mkdir -p rd/usr/lib/aarch64-linux-gnu rd/lib/aarch64-linux-gnu
cp -r /usr/lib/aarch64-linux-gnu/gconv rd/usr/lib/aarch64-linux-gnu/; cp -L /usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1 rd/lib/
cp /usr/bin/mtp-files /usr/bin/mtp-folders /usr/bin/mtp-sendfile /usr/bin/mtp-getfile rd/bin/; wanted="rd/bin/mtp-files rd/bin/mtp-sendfile"
while [ -n "$wanted" ]; do
	more=
	for library in $(aarch64-linux-gnu-objdump -p $wanted | awk '/NEEDED/ { print $2 }' | sort -u); do
		[ -e "rd/lib/aarch64-linux-gnu/$library" ] || [ "$library" = ld-linux-aarch64.so.1 ] && continue
		cp -L "$(find /usr/lib/aarch64-linux-gnu -maxdepth 1 -name "$library")" rd/lib/aarch64-linux-gnu/
		more="$more rd/lib/aarch64-linux-gnu/$library"
	done
	wanted=$more
done
cp -r /adbd/adbd /adbd/lib rd/opt/vortex-adbd/; ln -s /opt/vortex-adbd/lib/ld-linux-armhf.so.3 rd/lib/
echo "AAAA test@host" > rd/adb_keys	# adbd only has to ask for a key here
n=100
for wanted in configfs dummy_hcd libcomposite usb_f_acm usb_f_fs usb_f_ncm cdc_acm cdc_ncm; do
	modprobe -S "$release" --show-depends $wanted | awk '$1 == "insmod" { print $2 }'
done | awk '!seen[$0]++' > modules
while read -r module; do n=$((n + 1)); xz -dc "$module" > "rd/mod/$n.ko" 2>/dev/null || cp "$module" "rd/mod/$n.ko"; done < modules
cat > rd/init <<'I'
#!/bin/busybox sh
/bin/busybox --install -s /bin; export PATH=/bin
mkdir -p /proc /sys /dev /config /run /tmp /root
mount -t proc proc /proc; mount -t sysfs sysfs /sys; mount -t devtmpfs devtmpfs /dev; mkdir /dev/pts; mount -t devpts devpts /dev/pts
for m in /mod/*.ko; do insmod $m || echo "insmod $m failed"; done
mount -t configfs configfs /config
G=/config/usb_gadget/vortexdiag U=$(ls /sys/class/udc)
bad=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1: $2"; else echo "FAIL $1: $2 (expected $3)"; bad=$((bad + 1)); fi; }
back() { if ms=$(probe hello $2); then echo "PASS $1: answers after $ms ms"; else echo "FAIL $1: no answer in $2 ms"; bad=$((bad + 1))
	cat /run/gadget.log /run/vortex-adbd.log; cat $G/UDC /sys/class/udc/$U/state; ls $G/configs/c.1; fi; }
now() { awk '{ print int($1 * 1000) }' /proc/uptime; }
# NAME COMMAND...: the connection is lost by COMMAND; a new adbd has to answer, still answer 2 s later, all within 5 s
lost() {
	name=$1 old=$(adbd_pid) start=$(now); shift
	"$@" || echo "   $name: the command said $?"
	while [ "$(adbd_pid)" = "$old" ] && [ $(($(now) - start)) -lt 15000 ]; do usleep 10000; done
	probe hello 15000 > /dev/null; took=$(($(now) - start)); sleep 2
	back "$name: $took ms after the loss, and 2 s later" 1000
	check "$name: new adbd, within 5 s" "$([ "$(adbd_pid)" != "$old" ] && [ $took -lt 5000 ] && echo yes)" yes
}
pull() { echo disconnect > /sys/class/udc/$U/soft_connect; sleep 2; echo connect > /sys/class/udc/$U/soft_connect; }
unconfigure() { device=$(dirname $(grep -l VORTEXV3-DIAG /sys/bus/usb/devices/*/serial)); echo 0 > $device/bConfigurationValue; sleep 1
	{ echo 1 > $device/bConfigurationValue; } 2>/dev/null; }	# the phone may have come back as a new device by then
functions() { (cd $G/configs/c.1; ls -d *.*) | xargs; }
adbd_pid() { ps -o pid,args | awk '$2 ~ /ld-linux-armhf/ { print $1 }'; }
serial() { for i in $(seq 50); do [ -c /dev/ttyACM0 ] && break; usleep 100000; done; [ -c /dev/ttyACM0 ] && echo yes || echo no; }

# As the initramfs does (initramfs/vortex-arm64-emmc): the serial console alone, bound
mkdir -p $G/strings/0x409 $G/configs/c.1/strings/0x409 $G/functions/acm.usb0
echo 0x0e8d > $G/idVendor; echo 0x201c > $G/idProduct; echo VORTEXV3-DIAG > $G/strings/0x409/serialnumber
ln -s $G/functions/acm.usb0 $G/configs/c.1/acm.usb0; echo $U > $G/UDC
check "before: serial console" "$(serial)" yes

echo "== control: adbd without the program, as before"
mkdir -p $G/functions/ffs.adb /dev/usb-ffs/adb; mount -t functionfs adb /dev/usb-ffs/adb
/lib/ld-linux-armhf.so.3 --library-path /opt/vortex-adbd/lib /opt/vortex-adbd/adbd > /run/control.log 2>&1 &
while [ ! -e /dev/usb-ffs/adb/ep2 ]; do usleep 50000; done
echo > $G/UDC; rm $G/configs/c.1/acm.usb0; ln -s $G/functions/ffs.adb $G/configs/c.1/ffs.adb; ln -s $G/functions/acm.usb0 $G/configs/c.1/acm.usb0; echo $U > $G/UDC
back "control: first connection" 20000
probe reset; check "control: adbd after a bus reset (the defect)" "$(probe hello 15000 || echo silent)" silent
check "control: its worker" "$(cat /proc/$(adbd_pid)/task/*/comm | grep -c UsbFfs-worker)" 0
tail -2 /run/control.log
kill -9 $(adbd_pid); sleep 1; umount /dev/usb-ffs/adb
echo > $G/UDC 2>/dev/null; rm $G/configs/c.1/ffs.adb; echo $U > $G/UDC; serial > /dev/null

echo "== vortex-adb-gadget"
gadget > /run/gadget.log 2>&1 & service=$!
back "start" 20000
check "functions" "$(functions)" "acm.usb0 ffs.adb"; check "serial console" "$(serial)" yes
for turn in 1 2 3; do lost "bus reset $turn" probe reset; done
probe reset; probe reset; back "two bus resets at once" 5000
lost "cable out 2 s" pull
lost "computer drops the configuration 1 s" unconfigure
lost "adbd killed" kill -9 $(adbd_pid)
before=$(awk '/ctxt/ { n += $2 } END { print n }' /proc/$service/status); sleep 10
check "wakeups in 10 s of quiet" "$(($(awk '/ctxt/ { n += $2 } END { print n }' /proc/$service/status) - before))" 0
check "one adbd" "$(adbd_pid | wc -l)" 1
mv /opt/vortex-adbd/adbd /opt/vortex-adbd/away; kill -9 $(adbd_pid); sleep 4
check "adbd unusable: functions" "$(functions)" acm.usb0; check "adbd unusable: serial console" "$(serial)" yes
mv /opt/vortex-adbd/away /opt/vortex-adbd/adbd; back "adbd usable again" 40000
kill $service; wait $service; check "ended: exit status" $? 0
check "ended: functions" "$(functions)" acm.usb0; check "ended: serial console" "$(serial)" yes
check "ended: adbd" "$(adbd_pid | wc -l)" 0
gadget >> /run/gadget.log 2>&1 & service=$!; back "started again" 20000
kill -9 $service; sleep 1; check "program killed: adbd" "$(adbd_pid | wc -l)" 0
gadget >> /run/gadget.log 2>&1 & back "started after that" 5000
kill %1 2>/dev/null; killall gadget; sleep 1

echo "== Settings > Bluetooth & USB and Network > Hotspot & tethering (flip-usb)"
# The phone's kernel has no message queues; and the files' owner is not root
echo 0 > /proc/sys/fs/mqueue/queues_max 2>/dev/null
echo 0123456789abcdef0123456789abcdef > /etc/machine-id
mkdir -p /var/lib/flip/media/Downloads; echo hello-from-phone > /var/lib/flip/media/phone.txt; echo no > /outside.txt
mount -t tmpfs -o size=30m tmpfs /var/lib/flip/media; mkdir /var/lib/flip/media/Downloads; echo hello-from-phone > /var/lib/flip/media/phone.txt
echo hidden > /var/lib/flip/media/.hidden; chown -R 10100:10100 /var/lib/flip/media; chmod 700 /var/lib/flip/media
dd if=/dev/urandom of=/tmp/up.bin bs=1M count=12 2>/dev/null; cp /tmp/up.bin /tmp/cut.bin; dd if=/dev/zero of=/tmp/toobig bs=1M count=40 2>/dev/null
gadget >> /run/gadget.log 2>&1 & service=$!
export VORTEX_USB_RELOAD="kill -HUP $service" VORTEX_USB_NETWORK=true	# NetworkManager and the firewall: test-vortex-usb-network.sh
back "started" 20000; sleep 1
name() { cat $(dirname $(grep -l VORTEXV3-DIAG /sys/bus/usb/devices/*/serial))/idProduct; }
mtpd() { ps -o pid,args | awk '$2 == "umtprd" { print $1 }'; }
settle() { probe hello 15000 > /dev/null; sleep 2; }
media=/var/lib/flip/media
files() { # NAME: a file each way, as a computer does it
	rm -f $media/Downloads/up.bin /tmp/got
	timeout 60 mtp-files > /tmp/files 2>&1; id=$(awk '/File ID/ { id = $3 } /Filename: phone.txt/ { print id }' /tmp/files)
	timeout 60 mtp-getfile $id /tmp/got > /tmp/get 2>&1
	timeout 120 mtp-sendfile /tmp/up.bin /Downloads > /tmp/put 2>&1
	check "$1: file from the phone" "$(cat /tmp/got 2>/dev/null)" hello-from-phone
	check "$1: 12 MB to the phone" "$(md5sum < $media/Downloads/up.bin)" "$(md5sum < /tmp/up.bin)"
	[ -s $media/Downloads/up.bin ] || { tail -4 /tmp/files; tr '\r' '\n' < /tmp/put | grep -v Progress | tail -4; cat /run/vortex-umtprd.log.old /run/vortex-umtprd.log | grep Error; tail -8 /run/vortex-adbd.log.old; }
}
usb() { flip-usb status | tr '\t\n' '= '; }
check "all off" "$(usb)" "file-transfer=off networking=off tethering=off connected=1 "
flip-usb set file-transfer on; check "file transfer on: exit status" $? 0; settle
check "file transfer: status" "$(usb)" "file-transfer=on networking=off tethering=off connected=1 "
check "file transfer: functions" "$(functions)" "acm.usb0 ffs.adb ffs.mtp"; check "file transfer: product" "$(name)" 201f
back "file transfer: ADB" 5000; check "file transfer: serial console" "$(serial)" yes
check "umtprd's user" "$(awk '/^Uid/ { print $2, $3, $4, $5 }' /proc/$(mtpd)/status)" "10100 10100 10100 10100"
files "file transfer"
check "file's owner and mode" "$(stat -c '%u %a' $media/Downloads/up.bin)" "10100 600"
check "hidden file listed" "$(grep -c hidden /tmp/files)" 0
rm $media/Downloads/up.bin; timeout 120 mtp-sendfile /tmp/toobig /Downloads > /tmp/put 2>&1
check "storage full is an error" "$(grep -c 'Error sending file' /tmp/put)" 1; rm -f $media/Downloads/*
for turn in 1 2 3; do lost "file transfer: bus reset $turn" probe reset; done; files "after bus resets"
lost "file transfer: cable out 2 s" pull; files "after the cable"
lost "file transfer: adbd killed" kill -9 $(adbd_pid); files "after adbd killed"
lost "umtprd killed" kill -9 $(mtpd); files "after umtprd killed"
(timeout 60 mtp-sendfile /tmp/cut.bin /Downloads > /dev/null 2>&1) & cut=$!; sleep 1; lost "bus reset during a transfer" probe reset
wait $cut; settle; files "after that"		# the client that was cut off resets the bus once more itself
sleep 3; lines=$(wc -l < /run/gadget.log); before=$(awk '/ctxt/ { n += $2 } END { print n }' /proc/$service/status); sleep 10
check "wakeups in 10 s of quiet" "$(($(awk '/ctxt/ { n += $2 } END { print n }' /proc/$service/status) - before))" 0
check "connections made in that time" "$(($(wc -l < /run/gadget.log) - lines))" 0
flip-usb set tethering on; check "tethering on: exit status" $? 0; settle
check "both: status" "$(usb)" "file-transfer=on networking=off tethering=on connected=1 "
check "both: functions" "$(functions)" "acm.usb0 ffs.adb ffs.mtp ncm.usb0"; check "both: product" "$(name)" 2020
back "both: ADB" 5000; files "both"
# The computer's end into a network of its own, so that the packets cross USB. That end is up first: Linux's usbnet loses
# a "connected" that comes within the first ms of its opening, and only this emulated cable is that fast
network() { # NAME
	computer=$(basename $(ls -d $(dirname $(grep -l VORTEXV3-DIAG /sys/bus/usb/devices/*/serial))/*/net/*))
	unshare -n sleep 600 > /dev/null 2>&1 & holder=$!; sleep 1
	ip link set $computer netns $holder; ip link set usb0 down
	nsenter -t $holder -n sh -c "ip addr add 10.42.0.2/24 dev $computer; ip link set $computer up"; sleep 1
	ip addr add 10.42.0.1/24 dev usb0 2>/dev/null; ip link set usb0 up; sleep 2
	nsenter -t $holder -n ping -c 5 -s 1400 -W 2 10.42.0.1 > /tmp/ping 2>&1
	check "$1" "$(grep -c '^1408 bytes' /tmp/ping)" 5; [ "$(grep -c '^1408 bytes' /tmp/ping)" = 5 ] || { cat /tmp/ping; ip addr show usb0; ip neigh; nsenter -t $holder -n sh -c "ip addr; ip neigh"; }
	kill $holder; sleep 1
}
network "tethering: packets"
address=$(cat /sys/class/net/usb0/address); check "tethering: Windows name" "$(cat $G/functions/ncm.usb0/os_desc/interface.ncm/compatible_id)" WINNCM
lost "both: bus reset" probe reset; network "tethering: packets after a bus reset"; files "both, after a bus reset"
flip-usb set file-transfer off; settle; check "tethering alone: functions" "$(functions)" "acm.usb0 ffs.adb ncm.usb0"; check "umtprd ended" "$(mtpd)" ""
check "tethering alone: product" "$(name)" 201e; back "tethering alone: ADB" 5000
flip-usb set tethering off; settle; check "off: functions" "$(functions)" "acm.usb0 ffs.adb"; check "off: usb0" "$(ls /sys/class/net | grep -c usb0)" 0
check "off: product" "$(name)" 201c
flip-usb set networking on; settle; check "networking alone: functions" "$(functions)" "acm.usb0 ffs.adb ncm.usb0"
check "networking alone: status" "$(usb)" "file-transfer=off networking=on tethering=off connected=1 "
flip-usb set tethering on; flip-usb set networking off; settle; check "networking off, tethering stays" "$(usb)" "file-transfer=off networking=off tethering=on connected=1 "
flip-usb set tethering off; settle; check "both off: functions" "$(functions)" "acm.usb0 ffs.adb"
flip-usb set tethering on; settle; check "the same address again" "$(cat /sys/class/net/usb0/address)" "$address"; flip-usb set tethering off; settle
mv /usr/local/sbin/umtprd /usr/local/sbin/away; flip-usb set file-transfer on > /tmp/said; check "umtprd missing: exit status" "$? $(cat /tmp/said)" "1 failed"; settle
check "umtprd missing: status" "$(usb)" "file-transfer=off networking=off tethering=off connected=1 "
check "umtprd missing: functions" "$(functions)" "acm.usb0 ffs.adb"; back "umtprd missing: ADB" 5000; check "umtprd missing: serial console" "$(serial)" yes
mv /usr/local/sbin/away /usr/local/sbin/umtprd; flip-usb set file-transfer on; settle; files "usable again"
for turn in 1 2 3 4; do [ -n "$(mtpd)" ] && kill -9 $(mtpd); settle; done
check "umtprd keeps dying: functions" "$(functions)" "acm.usb0 ffs.adb"; check "umtprd keeps dying: status" "$(usb)" "file-transfer=failed networking=off tethering=off connected=1 "
back "umtprd keeps dying: ADB" 5000
kill $service; wait $service; check "ended: functions" "$(functions)" acm.usb0; check "ended: serial console" "$(serial)" yes
cat /run/gadget.log
dmesg | grep -E 'BUG|WARNING|Oops|Call trace' && bad=$((bad + 1))
[ $bad = 0 ] && echo "PASS: all"; poweroff -f
I
chmod +x rd/init; (cd rd && find . | cpio -o -H newc --quiet) | gzip > rd.gz
timeout 900 qemu-system-aarch64 -M virt -cpu cortex-a53 -smp 2 -m 512 -nographic -kernel "$kernel" -initrd rd.gz \
	-append "console=ttyAMA0 quiet panic=-1" -no-reboot < /dev/null | tee log
grep -q '^PASS: all' log
