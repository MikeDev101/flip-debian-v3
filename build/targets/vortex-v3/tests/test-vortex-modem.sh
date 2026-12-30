#!/usr/bin/env bash
# Host test of the modem's start at boot (vortex-modem, vortex-boot-mode, the AT handover, the computer's helper) against
# a made-up phone in a temporary folder. Touches no phone. Not covered: the real modem, services, watchdog and udev.
#   test-vortex-modem.sh [OVERLAY]    another copy of the overlay, to show that the test fails on a faulty one
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(realpath "$here/../../../..")
overlay=$(realpath "${1:-$here/../rootfs/overlay}")
work=$(mktemp -d)
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "${work:?}"' EXIT
fails=0
ok() { echo "ok    $1"; }
bad() { echo "FAIL  $1"; fails=$((fails + 1)); }
is() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1: expected '$3', got '$2'"; fi; }
has() { if grep -q -- "$2" "$R/out"; then ok "$1"; else bad "$1: no '$2' in: $(cat "$R/out")"; fi; }
there() { if [ -e "$R/$2" ]; then ok "$1"; else bad "$1: no $2"; fi; }
gone() { if [ ! -e "$R/$2" ]; then ok "$1"; else bad "$1: $2 is there"; fi; }
N=sys/bus/platform/devices/10014000.modem

phone() {	# phone NAME MODEM(ready|crash|hang|dies) AT-EXIT: a phone just started
	R=$work/$1; mkdir -p "$R"/{$N,dev,bin,etc/flip,proc/sys/kernel/random,sys/class/watchdog/watchdog0}
	mkdir -p "$R"/{run,var/lib/vortex-modem,usr/local/lib/vortex-modem/stock}
	echo boot-2 >"$R/proc/sys/kernel/random/boot_id"
	echo 'console=tty0 androidboot.bootreason=usb androidboot.force_normal_boot=1' >"$R/cmdline"
	echo md1:0 >"$R/$N/state"; : >"$R/$N/control"; : >"$R/dev/watchdog"; : >"$R/dev/wwan0at0"; : >"$R/log"
	echo active >"$R/sys/class/watchdog/watchdog0/state"
	(cd "$R/usr/local/lib/vortex-modem/stock" && echo a >payload.tgz && echo b >property-sink && sha256sum payload.tgz property-sink >SHA256SUMS)
	printf '#!/bin/sh\necho "services $1" >>"%s/log"; [ ! -e "%s/fail-$1" ]\n' "$R" "$R" >"$R/usr/local/lib/vortex-modem/phone-services.sh"
	printf 'import sys\nopen("%s/log","a").write("at "+sys.argv[1]+"\\n")\nif "%s"=="dies": open("%s/%s/state","w").write("md1:5")\nsys.exit(%s if sys.argv[1] in ("handover","standby") else %s)\n' \
		"$R" "$2" "$R" "$N" "$3" "${4:-0}" >"$R/usr/local/lib/vortex-modem/vortex-ccci-at.py"
	printf '#!/bin/sh\necho "udevadm $*" >>"%s/log"\n' "$R" >"$R/bin/udevadm"
	# the modem driver, a module (vortex-modem loads it): loads unless told it fails
	printf '#!/bin/sh\n[ "$1" = vortex_ccci ] && [ ! -e "%s/fail-module" ]\n' "$R" >"$R/bin/modprobe"
	# routing rules: "del" ends the loops at once; a link made is there; notes when ModemManager had the port already
	printf '#!/bin/sh\n[ -e "%s/run/vortex-modem/ready" ] && printf "LATE "\necho "$*"\ncase "$*" in *" del "* | *show*) exit 1 ;; "link add"*) [ ! -e "%s/fail-link" ] ;; esac\n' "$R" "$R" >"$R/bin/ip.real"
	printf '#!/bin/sh\n"%s/bin/ip.real" "$@" >>"%s/ip.log"\n' "$R" "$R" >"$R/bin/ip"
	printf '#!/bin/sh\necho "nmcli $*" >>"%s/log"\n[ -e "%s/deaf" ] || echo "$3" >"%s/power"\n' "$R" "$R" "$R" >"$R/bin/nmcli"
	printf '#!/bin/sh\necho "modem.generic.power-state : $(sed s/off/low/ "%s/power" 2>/dev/null)"\n' "$R" >"$R/bin/mmcli"
	printf '#!/bin/sh\necho "systemctl $*" >>"%s/log"\n' "$R" >"$R/bin/systemctl"
	# the SIM's PIN: typed when the file is there
	printf '#!/bin/sh\necho "lock $*" >>"%s/log"\nwhile [ ! -e "%s/pin" ]; do sleep 0.05; done\nrm -f "%s/run/vortex-modem/sim-locked"\n' "$R" "$R" "$R" >"$R/usr/local/lib/vortex-modem/vortex-sim-lock"
	chmod +x "$R"/bin/* "$R"/usr/local/lib/vortex-modem/{phone-services.sh,vortex-sim-lock}
	ln -s "$overlay/usr/local/sbin/vortex-boot-mode" "$R/bin/"
	(	# the modem: does what the control file says
		cd "$R/$N"
		while sleep 0.05; do
			case $(cat control 2>/dev/null) in
			start)	: >control; echo "power on, mark $(cat "$R/var/lib/vortex-modem/starting" 2>/dev/null)" >>"$R/log"
				echo md1:1 >state; sleep 0.1
				case $2 in ready | dies) echo md1:3 >state; sleep 0.1; echo md1:4 >state ;; crash) echo md1:5 >state ;; esac ;;
			stop)	: >control; echo "power off" >>"$R/log"; echo md1:0 >state ;;
			esac
		done
	) & SIM=$!
}
modem() { VORTEX_ROOT=$R VORTEX_TEST_PATH=$R/bin VORTEX_CMDLINE=$R/cmdline VORTEX_BOOT_CLASS=$R/run/vortex-boot-class VORTEX_READY_S=${READY_S:-8} VORTEX_RADIO_S=1 \
	exec "$overlay/usr/local/sbin/vortex-modem" "$@" >"$R/out" 2>&1; }
run() { rc=0; (modem "$@") || rc=$?; }
end() { sleep 0.2; kill "$SIM" 2>/dev/null || true; }

mode() {	# mode CMDLINE [FILE-CONTENT]
	echo "$1" >"$work/cmdline"; : >"$work/class"; local file=$work/none
	if [ $# = 2 ]; then printf "$2" >"$work/class"; file=$work/class; fi
	VORTEX_CMDLINE=$work/cmdline VORTEX_BOOT_CLASS=$file "$overlay/usr/local/sbin/vortex-boot-mode"
}
usb='console=tty0 androidboot.bootreason=usb androidboot.force_normal_boot=1'
echo "--- boot mode, from the initramfs"
is "normal" "$(mode "$usb" 'BOOT_CLASS=normal\nBOOT_REASON=default\nLK_CHARGING=0\n')" normal
is "recovery" "$(mode "$usb" 'BOOT_CLASS=recovery\nBOOT_REASON=key\nLK_CHARGING=0\n')" recovery
is "LK asked for charging" "$(mode "$usb" 'BOOT_CLASS=normal\nBOOT_REASON=observe\nLK_CHARGING=1\n')" charging
is "no newline at the end" "$(mode "$usb" 'BOOT_CLASS=normal\nLK_CHARGING=1')" charging
is "the file goes before the command line" "$(mode 'androidboot.mode=charger' 'BOOT_CLASS=normal\nLK_CHARGING=0\n')" normal
is "but not before the override" "$(mode 'vortex.boot_mode=charging' 'BOOT_CLASS=normal\nLK_CHARGING=0\n')" charging
echo "--- boot mode, a file that is not right"
for content in '' 'garbage\n' 'BOOT_CLASS=\nLK_CHARGING=\n' 'BOOT_CLASS=normal\n' 'BOOT_CLASS=normally\nLK_CHARGING=0\n' 'BOOT_CLASS=normal\nLK_CHARGING=yes\n' '\001\377*\n'; do
	is "the command line decides, normal: '$content'" "$(mode "$usb" "$content")" normal
	is "the command line decides, charging: '$content'" "$(mode 'androidboot.mode=charger' "$content")" charging
done
is "LK's charging counts without a class" "$(mode "$usb" 'x\nLK_CHARGING=1\n')" charging
is "never run as shell" "$(mode "$usb" "BOOT_REASON=\$(touch $work/ran)\n\`touch $work/ran\`\nBOOT_CLASS=normal\nLK_CHARGING=0\n"; [ ! -e "$work/ran" ] || echo ran)" normal
echo "--- boot mode, no file"
is "a plain boot" "$(mode 'console=tty0')" normal
is "USB power is no mode" "$(mode "$usb")" normal
for word in androidboot.mode=charger vortex.lk_bootmode=8 vortex.lk_bootmode=9 androidboot.bootmode=8 androidboot.bootmode=9 vortex.boot_mode=charging; do
	is "$word" "$(mode "$usb $word")" charging
done
for word in vortex.lk_bootmode=0 vortex.lk_bootmode=88 androidboot.bootmode=normal; do is "$word" "$(mode "$usb $word")" normal; done
is "recovery" "$(mode 'vortex.recovery=1')" recovery
is "recovery before charging" "$(mode 'androidboot.bootmode=recovery androidboot.mode=charger vortex.boot_mode=charging')" recovery

echo "--- a start that works"
phone good ready 0; run check; is "check" $rc 0; run start; end
is "start" $rc 0; there "ModemManager may have the port" run/vortex-modem/ready
gone "no mark left" var/lib/vortex-modem/starting; there "counted as this boot's start" run/vortex-ccci/started
is "in this order" "$(tr '\n' ';' <"$R/log")" "services up;services arm;power on, mark boot-2;at handover;udevadm trigger --action=change --subsystem-match=wwan --subsystem-match=net --parent-match=$R/$N;"
is "guard: every link, IPv4 and IPv6, TCP and UDP" "$(grep -cE '^-[46] rule add pref 1 iif wwan0(-[123])? ipproto (tcp|udp) dport 1-32767 blackhole$' "$R/ip.log")" 16
is "each link also has the stock name" "$(grep -E '^link property add' "$R/ip.log" | tr '\n' ';')" "link property add dev wwan0 altname ccmni0;link property add dev wwan0-1 altname ccmni1;link property add dev wwan0-2 altname ccmni2;link property add dev wwan0-3 altname ccmni3;"
is "the phone's own addresses are moved, not dropped" "$(grep -nE '^-4 rule (add pref 2|del pref 0)' "$R/ip.log" | cut -d' ' -f3 | tr '\n' ' ')" "add del "
is "three more links" "$(grep -cE '^link add wwan0-([123]) parentdev wwan0 type wwan linkid \1$' "$R/ip.log")" 3
is "all before ModemManager has the port" "$(grep -c LATE "$R/ip.log" || true)" 0
is "watchdog closed properly" "$(tail -c1 "$R/dev/watchdog")" V
run check; is "no second start" $rc 1
phone again ready 0; run start; run stop; end
is "stop" $rc 0; is "modem off" "$(cat "$R/$N/state")" md1:0; gone "port closed to ModemManager" run/vortex-modem/ready
run check; is "none after a stop either" $rc 1; has "says so" "already started"

echo "--- skipped, nothing touched"
skip() { run start; end; is "$1" $rc 1; has "$1, why" "$2"; is "$1, nothing ran" "$(cat "$R/log")" ""; }
phone charging ready 0; echo 'vortex.boot_mode=charging' >"$R/cmdline"; skip "charging boot" "charging boot"
phone lkcharge ready 0; printf 'BOOT_CLASS=normal\nLK_CHARGING=1\n' >"$R/run/vortex-boot-class"; skip "LK charging, Debian started" "charging boot"
phone recovery ready 0; echo 'vortex.recovery=1' >"$R/cmdline"; skip "recovery" "recovery boot"
phone unbound ready 0; end; rm "${R:?}/${N:?}/control" "${R:?}/${N:?}/state"; skip "driver without a modem" "bootloader left none"
phone nomodule ready 0; end; rm "${R:?}/${N:?}/control" "${R:?}/${N:?}/state"; touch "$R/fail-module"; skip "the driver does not load" "does not load"
phone nostock ready 0; : >"$R/usr/local/lib/vortex-modem/stock/SHA256SUMS"; skip "no stock services" "not installed"
phone running ready 0; echo md1:4 >"$R/$N/state"; skip "already running" "md1:4"
run stop; is "a modem started by hand is left alone" "$(cat "$R/$N/control" "$R/log")" ""
phone byhand ready 0; mkdir -p "$R/run/vccci-stock"; touch "$R/run/vccci-stock/up"; skip "services up by hand" "already started"
phone damaged ready 0; echo x >"$R/usr/local/lib/vortex-modem/stock/payload.tgz"; skip "damaged payload" "damaged"

echo "--- a start that took the phone down"
phone loop ready 0; echo boot-1 >"$R/var/lib/vortex-modem/starting"
run check; is "the next boot leaves it off" $rc 1; has "says so" "phone going down"
run start; end; is "the boot after tries again" $rc 0

echo "--- starts that fail"
failed() { end; is "$1" $rc 1; gone "$1: no port for ModemManager" run/vortex-modem/ready; gone "$1: no mark" var/lib/vortex-modem/starting
	gone "$1: no longer starting" run/vortex-modem/starting; is "$1: modem off" "$(cat "$R/$N/state")" md1:0; is "$1: services down" "$(grep -c 'services down' "$R/log")" 1; }
phone crash crash 0; run start; failed "the modem crashes"; has "names the state" md1:5
phone hang hang 0; READY_S=2 run start; failed "the modem never answers"
phone dies dies 0; run start; failed "it crashes at radio on"
phone deaf ready 1; run start; failed "no answer to radio on"
phone nodog ready 0; echo inactive >"$R/sys/class/watchdog/watchdog0/state"; run start; failed "no watchdog"
is "never powered on without a watchdog" "$(grep -c 'power on' "$R/log" || true)" 0
phone nolink ready 0; touch "$R/fail-link"; run start; failed "no network links"
phone noup ready 0; touch "$R/fail-up"; run start; failed "the services do not start"
phone killed hang 0; READY_S=60 modem start & pid=$!; sleep 3; there "a start in progress is marked" var/lib/vortex-modem/starting; there "and told to the interface" run/vortex-modem/starting
rc=0; kill -TERM $pid; wait $pid || rc=$?; failed "stopped halfway"

echo "--- radio on, but not for ModemManager"
phone switches ready 0; run start; end; there "the switches are looked at once the SIM is ready" run/vortex-modem/data-changed
phone early ready 0; run start; end; gone "no longer starting" run/vortex-modem/starting
phone empty ready 4; run start; end; gone "no longer starting there either" run/vortex-modem/starting; there "no SIM is told to the interface" run/vortex-modem/no-sim; gone "no port for ModemManager there either" run/vortex-modem/ready
phone nosim ready 3; run start; end; is "no usable SIM is no failure" $rc 0; gone "no port for ModemManager" run/vortex-modem/ready
phone pin ready 5; run start; is "a locked SIM is no failure" $rc 0; there "it is told to the interface" run/vortex-modem/sim-locked
gone "no port for ModemManager before the PIN" run/vortex-modem/ready; gone "and the start has ended" run/vortex-modem/starting
is "the PIN has its service" "$(grep -c '^systemctl start --no-block vortex-sim-lock.service$' "$R/log")" 1
sed -i 's/sys.exit(5 /sys.exit(0 /' "$R/usr/local/lib/vortex-modem/vortex-ccci-at.py"; : >"$R/log"
modem unlock & pid=$!; sleep 0.4; gone "waits for the PIN" run/vortex-modem/ready; touch "$R/pin"; rc=0; wait $pid || rc=$?; end
is "open: ends well" $rc 0; there "ModemManager gets the port after the PIN" run/vortex-modem/ready; gone "no longer locked" run/vortex-modem/sim-locked
gone "no longer starting after the PIN" run/vortex-modem/starting; is "does not stop itself" "$(grep -c systemctl "$R/log" || true)" 0
phone pinflight ready 5; run start; sed -i 's/sys.exit(5 /sys.exit(0 /' "$R/usr/local/lib/vortex-modem/vortex-ccci-at.py"; : >"$R/log"; run radio on; end
is "opened behind its back: the service is stopped first" "$(grep -m1 -oE 'systemctl .*|udevadm' "$R/log")" "systemctl stop vortex-sim-lock.service"; gone "and it is not locked" run/vortex-modem/sim-locked
phone pinstop ready 5; run start; run stop; end; gone "stop forgets the lock" run/vortex-modem/sim-locked; is "and stops its service" "$(grep -c 'systemctl stop vortex-sim-lock' "$R/log")" 1
phone flight ready 0; echo 1 >"$R/etc/flip/flight_mode"; run start; end
is "airplane mode: modem starts" $rc 0; is "the radio kept off, the SIM started, checked off again" "$(grep '^at' "$R/log" | tr '\n' ' ')" "at off at standby at off "
there "ModemManager gets the port in airplane mode too (Wi-Fi calling)" run/vortex-modem/ready; has "says so" "radio off (airplane mode), SIM ready"
phone flightpin ready 5; echo 1 >"$R/etc/flip/flight_mode"; run start; end
is "airplane mode, locked SIM: no failure" $rc 0; there "the lock told to the interface" run/vortex-modem/sim-locked; gone "no port before the PIN" run/vortex-modem/ready
phone loud ready 0 5; echo 1 >"$R/etc/flip/flight_mode"; run start; failed "airplane mode, radio stays on"; has "says so" "does not say that its radio is off"
phone mute ready 0 1; echo 1 >"$R/etc/flip/flight_mode"; run start; failed "airplane mode, no answer"

echo "--- the AT handover, on a terminal"
if python3 -I "$here/test-vortex-modem-at.py" "$repo/scripts/vortex-ccci-at.py"; then ok "handover"; else bad "handover"; fi

echo "--- radio off and on, for airplane mode"
phone radio ready 0; run start; : >"$R/log"
run radio off; is "off" "$rc $(cat "$R/log")" "0 nmcli radio wwan off"
run radio; is "says off" "$rc $(cat "$R/out")" "0 off"
run radio on; is "on, no second handover" "$rc $(tail -n1 "$R/log") $(grep -c '^at' "$R/log" || true)" "0 nmcli radio wwan on 0"
touch "$R/deaf"; run radio off; end; is "a radio that stays on is a failure" $rc 1
phone late ready 0; echo 1 >"$R/etc/flip/flight_mode"; run start; echo off >"$R/power"; : >"$R/log"; run radio; is "says off after such a boot" "$rc $(cat "$R/out")" "0 off"
echo 0 >"$R/etc/flip/flight_mode"; run radio on; end
is "after a boot in airplane mode, radio on is ModemManager's" "$rc $(grep -c '^at' "$R/log" || true) $(tail -n1 "$R/log")" "0 0 nmcli radio wwan on"
phone lateno ready 3; echo 1 >"$R/etc/flip/flight_mode"; run start; echo 0 >"$R/etc/flip/flight_mode"; run radio on; end
is "no usable SIM in airplane mode, then radio on: no failure" "$rc $(grep -c nmcli "$R/log" || true)" "0 0"
is "and it went the way of a boot" "$(grep -c '^at handover' "$R/log")" 1
phone nosimoff ready 4; run start; printf 'import sys\nopen("%s/log","a").write("at "+sys.argv[1]+"\\n")\nsys.exit({"power":5}.get(sys.argv[1],0))\n' "$R" >"$R/usr/local/lib/vortex-modem/vortex-ccci-at.py"
run radio; is "no SIM: says that the radio is on" "$rc $(cat "$R/out")" "0 on"
run radio off; end; is "no SIM: the radio is turned off too" "$rc $(tail -n1 "$R/log")" "0 at off"
printf 'raise SystemExit(5)\n' >"$R/usr/local/lib/vortex-modem/vortex-ccci-at.py"; echo md1:4 >"$R/$N/state"; run radio off; is "one that stays on is a failure" $rc 1
phone nomodem ready 0; run radio on; end; is "no modem to switch" $rc 3

echo "--- the computer's helper"
mkdir "$work/bin"
cat >"$work/bin/adb" <<'A'
#!/bin/sh
echo "$*" >>"$ADB_LOG"
case "$*" in *capacity*) echo 80 ;; *'is-active --quiet ModemManager'*) exit 1 ;; *'test -w'*) exit 1 ;; *'test -d /sys/module/vortex_ccci'*) exit 0 ;; esac
A
chmod +x "$work/bin/adb"; R=$work; rc=0
ADB_LOG=$work/adb.log PATH=$work/bin:$PATH "$repo/scripts/vortex-modem.sh" start >"$R/out" 2>&1 || rc=$?
is "driver without a modem: refused" $rc 1; has "says why" "bootloader left none"
is "no second driver" "$(grep -cE 'insmod|push' "$work/adb.log" || true)" 0

echo "--- unit, rule and manifest"
sed 's|/usr/local/sbin/vortex-modem [a-z]*|/bin/true|' "$overlay/etc/systemd/system/vortex-modem.service" >"$work/vortex-modem.service"
is "systemd takes the unit" "$(systemd-analyze verify "$work/vortex-modem.service" 2>&1 | grep vortex-modem || true)" ""
if grep -q "^ExecStop=/usr/local/sbin/vortex-modem stop" "$overlay/etc/systemd/system/vortex-modem.service"; then ok "stops its services itself"; else bad "no ExecStop: 90 s at every shutdown"; fi
if udevadm verify "$overlay/etc/udev/rules.d/78-vortex-modemmanager.rules" >"$R/out" 2>&1; then ok "udev takes the rule"; else bad "udev rule: $(cat "$R/out")"; fi
if ! grep -v "^#" "$overlay/etc/udev/rules.d/78-vortex-modemmanager.rules" | grep -q "KERNELS!="; then ok "no negated parent match"; else bad "KERNELS!= is always true"; fi
manifest=$(python3 -B "$here/../rootfs/stage.py" commands)
if grep -q 'systemctl enable.* vortex-modem\.service' <<<"$manifest"; then ok "on at boot"; else bad "not enabled"; fi
if python3 -B "$here/../rootfs/stage.py" snapshot >/dev/null && grep -q '^file 0644 @built/libmm-plugin-vortex.so /usr/lib/aarch64-linux-gnu/ModemManager/$' "$here/../rootfs/manifest.txt"; then ok "the plugin is in the image"; else bad "no plugin in the manifest"; fi
if grep -q 'systemctl enable ModemManager' <<<"$manifest"; then ok "ModemManager on"; else bad "ModemManager not enabled"; fi
[ $fails = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
