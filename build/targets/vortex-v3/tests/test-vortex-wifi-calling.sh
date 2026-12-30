#!/usr/bin/env bash
# Host test of vortex-wifi-calling (what the modem is told about Wi-Fi) with made-up iw, ip, nmcli and flip-modemd: the
# commands and their fields as stock's offload service sends them, for each Wi-Fi state. Made-up addresses only.
# Not covered: the modem's use of them (on the phone).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
script=$here/../rootfs/overlay/usr/local/sbin/vortex-wifi-calling
ims=$here/../rootfs/overlay/usr/local/sbin/vortex-ims
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
cc -Wall -Wextra -Werror -o "$work/vortex-calling-mode" "$here/../tools/vortex-calling-mode.c"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: got '$2', expected '$3'"; fails=$((fails + 1)); fi; }

# setup STATE [refuse]: STATE up (associated), on (not associated), down; refuse: the modem answers ERROR
setup() {
	rm -rf "$work/r" "$work/bin"; mkdir -p "$work/r/etc/flip" "$work/r/run/flip-device" "$work/r/proc" "$work/r/usr/local/lib/flip" "$work/r/sys/class/net/wlan0" "$work/bin"; : >"$work/log"
	python3 -c "import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])" "$work/r/run/flip-modem.sock"
	cp "$here/../rootfs/overlay/usr/local/lib/flip/vortex-publish" "$work/r/usr/local/lib/flip/"
	cp "$work/vortex-calling-mode" "$work/bin/"; echo "1000.25 900.00" >"$work/r/proc/uptime"
	echo 1500 >"$work/r/sys/class/net/wlan0/mtu"; echo 02:00:00:00:00:01 >"$work/r/sys/class/net/wlan0/address"
	case $1 in up | on) echo up ;; down) echo down ;; esac >"$work/r/sys/class/net/wlan0/operstate"
	if [ "$1" = up ]; then
		printf 'Connected to 02:00:00:00:00:aa (on wlan0)\n\tSSID: Test "Net"\n\tfreq: 2412.0\n\tsignal: -61 dBm\n' >"$work/iw"
	else printf 'Not connected.\n' >"$work/iw"; fi
	printf '#!/bin/sh\ncat "%s"\n' "$work/iw" >"$work/bin/iw"
	cat >"$work/bin/ip" <<'E'
#!/bin/sh
case "$*" in
*-4*) echo "3: wlan0    inet 192.0.2.10/24 brd 192.0.2.255 scope global dynamic wlan0" ;;
*-6*) echo "3: wlan0    inet6 2001:db8::10/64 scope global dynamic mngtmpaddr" ;;
esac
E
	cat >"$work/bin/nmcli" <<'E'
#!/bin/sh
case "$*" in
*IP4.GATEWAY*) echo 192.0.2.1 ;;
*IP6.GATEWAY*) echo 'fe80\:\:1' ;;
*DNS*) printf '192.0.2.53\n2001\\:db8\\:\\:53\n' ;;
esac
E
	printf '#!/bin/sh\necho "$2" >>"%s"\necho "$2" >>"%s"\n[ "%s" != refuse ] || { echo ERROR; exit 1; }\necho OK\n' "$work/log" "$work/all" "${2:-}" >"$work/bin/flip-modemd"
	# the switch as last told (off), whether the IMS programs need a restart for it (no), and systemctl's calls
	mkdir -p "$work/r/run/vortex-modem"; echo 0 >"$work/r/run/vortex-modem/wifi-calling"
	# the real calling mode (the options), never a restart of the IMS programs
	printf '#!/bin/sh\n[ "$1" != calling-mode ] || exec bash "%s" calling-mode\nexit 1\n' "$ims" >"$work/bin/vortex-ims"
	printf '#!/bin/sh\necho "systemctl $*" >>"%s"\n' "$work/log" >"$work/bin/systemctl"
	chmod +x "$work/bin"/*
}
run() { rc=0; VORTEX_ROOT=$work/r VORTEX_TEST_PATH=$work/bin "$script" "$@" >"$work/out" 2>&1 || rc=$?; }
line() { sed -n "$1p" "$work/log"; }
# the Wi-Fi commands alone (the calling mode, told once per run of the plugin, is checked further down)
wline() { grep -v EWFCP "$work/log" | sed -n "$1p"; }
wcount() { grep -vc EWFCP "$work/log"; }

setup up; run sync
check "associated: four commands" "$rc $(wcount)" "0 4"
check "on, cause 4|2" "$(wline 1)" 'AT+EWIFIEN="wlan0",1,6'
check "the network, the quote taken out of its name" "$(wline 2)" 'AT+EWIFIASC="wlan0",1,"Test Net","02:00:00:00:00:aa","802.11n",1500,"02:00:00:00:00:01"'
check "addresses, gateways, DNS (nmcli's escaped colons taken out)" "$(wline 3)" 'AT+EWIFIADDR="wlan0","192.0.2.10","2001:db8::10",24,64,"192.0.2.1","fe80::1",2,"192.0.2.53","2001:db8::53"'
check "signal in dBm, SNR 60" "$(wline 4)" 'AT+EWIFISIGLVL="wlan0",-61,"60"'
check "nothing of the network logged" "$(grep -c 'Test\|192.0.2' "$work/out" || true)" 0
run sync
check "the same again: nothing sent" "$rc $(wcount) $(cat "$work/out")" "0 4 "
sed -i 's/-61 dBm/-70 dBm/' "$work/iw"
: >"$work/log"; run sync
check "a new signal: that alone" "$rc $(cat "$work/log")" '0 AT+EWIFISIGLVL="wlan0",-70,"60"'
rm "$work/r/run/flip-modem.sock"; python3 -c "import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])" "$work/r/run/flip-modem.sock"
touch -d @1 "$work/r/run/flip-modem.sock"; : >"$work/log"; run sync
check "a new run of the plugin: all of it again" "$rc $(wcount)" "0 4"
setup on; run sync
check "on, not associated: on and not associated only" "$rc $(wline 1) $(wline 2) $(wcount)" '0 AT+EWIFIEN="wlan0",1,6 AT+EWIFIASC="wlan0",0,"","","802.11n",1500,"02:00:00:00:00:01" 2'
setup down; run sync
check "off: cause 4" "$(wline 1)" 'AT+EWIFIEN="wlan0",0,4'
setup down; printf '1\n' >"$work/r/etc/flip/flight_mode"; run sync
check "off in airplane mode: cause 8|4" "$(wline 1)" 'AT+EWIFIEN="wlan0",0,12'
setup up; printf '1\n' >"$work/r/etc/flip/flight_mode"; printf '1\n' >"$work/r/etc/flip/wifi_calling"; run sync
check "on in airplane mode with Wi-Fi calling: cause 8|4|2|1" "$(line 3)" 'AT+EWIFIEN="wlan0",1,15'
setup up; printf '1\n' >"$work/r/etc/flip/wifi_calling"
printf '1\n' >"$work/r/run/flip-device/wifi-calling-problem"; run sync
check "the switch moved: an earlier failure is over" "$([ -e "$work/r/run/flip-device/wifi-calling-problem" ] && echo kept || echo gone)" gone
check "Wi-Fi calling without airplane mode: no bit 1" "$(line 3)" 'AT+EWIFIEN="wlan0",1,6'
# the switch: told once when it changes (with VoLTE on: its bearer in AT+EIMSCFG), then not again
check "switched on: the Wi-Fi commands still sent once each, no error" "$(grep -c '^AT+EWIFI' "$work/log") $(grep -c 'No such file' "$work/out" || true)" "4 0"
check "switched on: Wi-Fi's bearer in the IMS settings, never AT+EIMSWFC" "$(line 1) $(grep -c EIMSWFC "$work/log") $(cat "$work/r/run/vortex-modem/wifi-calling")" 'AT+EIMSCFG=1,0,1,0,1,1 0 1'
run sync
check "the same switch again: not told again" "$(grep -c EIMS "$work/log")" 1
printf '0\n' >"$work/r/etc/flip/wifi_calling"; : >"$work/log"; run sync
check "switched off: the bearer off" "$(line 1)" 'AT+EIMSCFG=1,0,0,0,1,1'
setup up; printf '1\n' >"$work/r/etc/flip/wifi_calling"; printf '0\n' >"$work/r/etc/flip/volte"; run sync
check "VoLTE off: the IMS settings left off" "$(grep -c EIMS "$work/log") $(cat "$work/r/run/vortex-modem/wifi-calling")" '0 1'
setup up refuse; printf '1\n' >"$work/r/etc/flip/wifi_calling"; run sync
check "the switch refused: fails, told again next time" "$rc $(cat "$work/r/run/vortex-modem/wifi-calling")" '1 0'
setup up; printf '1\n' >"$work/r/etc/flip/wifi_calling"; printf '#!/bin/sh\n[ "$1" != calling-mode ] || exec bash "%s" calling-mode\n[ "$1" = wifi-due ]\n' "$ims" >"$work/bin/vortex-ims"; run sync
check "switched on while the IMS programs lack Wi-Fi calling's: they start again" "$(grep systemctl "$work/log")" 'systemctl --no-block restart vortex-ims.service'
# the settings before HD Calling's options, as long as those are not written: the same as before them
old() { printf '%s\n' "$1" >"$work/r/etc/flip/calling_preference"; }
option() { printf '%s\n' "$2" >"$work/r/etc/flip/calling_$1"; }      # automatic 1|0, roaming and connection 0 WiFi, 1 Cellular
roaming() { printf '%s\n' "$1" >"$work/r/run/flip-device/roaming"; : >"$work/log"; run sync; }
told() { grep -E 'EIMSCFG|EWFCP' "$work/log" | tr '\n' ' '; }
wifi_on='AT+EIMSCFG=1,0,1,0,1,1 ' wifi_off='AT+EIMSCFG=1,0,0,0,1,1 '
setup up; run sync
check "nothing written: cellular only, cellular preferred" "$(told)" 'AT+EWFCP=2 '
setup up; printf '1\n' >"$work/r/etc/flip/wifi_calling"; run sync
check "the oldest switch on: Wi-Fi allowed, cellular preferred" "$(told)" "${wifi_on}AT+EWFCP=2 "
setup up; old 3; run sync
check "Wi-Fi calling only before: Wi-Fi only, after the bearer" "$(told)" "${wifi_on}AT+EWFCP=3 "
run sync
check "the same again: not told again" "$(grep -c EWFCP "$work/log")" 1
setup up; old 1; printf '1\n' >"$work/r/etc/flip/wifi_calling"; run sync
check "Cellular only before beats the oldest switch" "$(told)" 'AT+EWFCP=2 '
setup up; old 2; run sync
check "Wi-Fi calling while roaming before, at home: none" "$(told)" 'AT+EWFCP=2 '
roaming 1; check "... roaming starts: Wi-Fi's bearer on, Wi-Fi preferred" "$(told)" "${wifi_on}AT+EWFCP=1 "
roaming 0; check "... roaming ends: Wi-Fi's bearer off" "$(told)" "${wifi_off}AT+EWFCP=2 "
# every combination of the options, at home, as roaming starts and as it ends: "HOME ROAMING HOME" as the modem is told
for row in "1 0 0|${wifi_on}AT+EWFCP=2 |AT+EWFCP=1 |AT+EWFCP=2 " "1 0 1|${wifi_on}AT+EWFCP=2 |AT+EWFCP=1 |AT+EWFCP=2 " \
	"1 1 0|${wifi_on}AT+EWFCP=2 |${wifi_off}|${wifi_on}" "1 1 1|${wifi_on}AT+EWFCP=2 |${wifi_off}|${wifi_on}" \
	"0 0 0|${wifi_on}AT+EWFCP=3 ||" "0 0 1|AT+EWFCP=2 |${wifi_on}AT+EWFCP=1 |${wifi_off}AT+EWFCP=2 " \
	"0 1 0|${wifi_on}AT+EWFCP=3 |${wifi_off}AT+EWFCP=2 |${wifi_on}AT+EWFCP=3 " "0 1 1|AT+EWFCP=2 ||"; do
	IFS='|' read -r options home away back <<<"$row"
	read -r a r c <<<"$options"
	setup up; option automatic "$a"; option roaming "$r"; option connection "$c"
	roaming 0; check "automatic $a, roaming $r, connection $c: at home" "$(told)" "$home"
	roaming 1; check "... roaming starts" "$(told)" "$away"
	roaming 0; check "... roaming ends" "$(told)" "$back"
done
setup up; old 0; option automatic 0; run sync
check "one option written: the others as the settings before them" "$(told)" 'AT+EWFCP=2 '
setup up; option automatic 0; option connection 0; run sync; option connection 1; : >"$work/log"; run sync
check "WiFi Only, then Cellular Only: the modem leaves Wi-Fi only (it refused mobile data)" "$(told)" "${wifi_off}AT+EWFCP=2 "
# what the HD Calling row waits for
state() { cat "$work/r/run/flip-device/$1" 2>/dev/null || echo none; }
setup up; option automatic 1; printf '1\n' >"$work/r/run/flip-device/volte"; run sync
check "registered and an option told: switching for 120 s" "$(state calling-switching) $(state volte-activating)" '1120 none'
rm "$work/r/run/flip-device/calling-switching"; sed -i 's/-61 dBm/-75 dBm/' "$work/iw"; run sync
check "only the signal changed: nothing is waited for" "$(state calling-switching)" none
setup up; option automatic 1; printf '0\n' >"$work/r/run/flip-device/volte"; run sync
check "not registered, Wi-Fi to register on: connecting" "$(state calling-switching) $(state volte-activating)" 'none 1120'
setup up; option automatic 1; printf '1500\n' >"$work/r/run/flip-device/volte-activating"; run sync
check "... a longer wait of the plugin's is kept" "$(state volte-activating)" 1500
setup down; option automatic 1; run sync
check "not registered and no Wi-Fi: nothing to wait for" "$(state calling-switching) $(state volte-activating)" 'none none'
setup up; option automatic 1; printf '0\n' >"$work/r/etc/flip/volte"; printf '1\n' >"$work/r/run/flip-device/volte"; run sync
check "HD Calling off: nothing to wait for" "$(state calling-switching)" none
setup up refuse; option automatic 1; run sync
check "refused: a problem" "$(state wifi-calling-problem)" 1
printf '#!/bin/sh\necho "$2" >>"%s"\necho OK\n' "$work/log" >"$work/bin/flip-modemd"; run sync
check "... over once the modem takes it" "$rc $(state wifi-calling-problem)" '0 none'
check "in all of this never a query of the mode or the IMS settings, stock's switch, nor the transport reports off" "$(grep -c 'EWFCP?\|EIMSCFG?\|EIMSWFC\|EIWLPLEN=0' "$work/all" || true)" 0
setup up; run sync
check "switched off: no restart" "$(grep -c systemctl "$work/log" || true)" 0
setup up; rm "$work/r/run/flip-modem.sock"; run sync
check "no modem: what it was told is forgotten" "$([ -e "$work/r/run/vortex-modem/wifi-calling" ] && echo kept || echo gone)" gone
setup up refuse; run sync
check "refused: all still sent (the mode too), fails" "$rc $(wc -l <"$work/log")" "1 5"
setup up; rm "$work/r/run/flip-modem.sock"; run sync
check "no modem: nothing" "$rc $(wc -l <"$work/log")" "0 0"
setup up; run
check "a word is needed" "$rc" 2
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
