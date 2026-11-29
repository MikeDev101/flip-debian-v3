#!/bin/bash
# Host tests for flip-ims + android-init-socket with fake vendor daemons and modem.
set -u
H=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d /tmp/flip-ims-test.XXXXXX)
cleanup() {
	sh "$H/flip-ims" stop >/dev/null 2>&1
	pkill -f "${W:?}/vbin" 2>/dev/null
	rm -rf "${W:?}"
}
trap cleanup EXIT
pass=0; fail=0
ok() { if [ "$1" = "$2" ]; then pass=$((pass+1)); echo "ok   - $3"; else fail=$((fail+1)); echo "FAIL - $3 (got '$1' want '$2')"; fi; }
waitfor() { for _ in $(seq 1 60); do eval "$1" && return 0; sleep 0.25; done; return 1; }
mkdir -p "$W/vbin" "$W/sock" "$W/radio" "$W/state"
for n in volte_md_status volte_imsm_93 volte_stack volte_ua volte_imcb; do
cat > "$W/vbin/$n" <<EOS
#!/bin/sh
# record which ANDROID_SOCKET_* fds we got and whether each is a real unix socket
env | grep '^ANDROID_SOCKET_' | sort | while IFS='=' read -r k v; do
  python3 -c "import os,stat,sys; print('\$k', stat.S_ISSOCK(os.fstat(int(sys.argv[1])).st_mode))" "\$v"
done > "$W/state/$n.env"
[ "$n" = volte_imsm_93 ] && touch "$W/radio/pttyims"
exec sleep 1000
EOS
chmod +x "$W/vbin/$n"; done
cat > "$W/at" <<EOF
#!/bin/sh
echo "\$1" >> "$W/atlog"
case "\$1" in
'AT+CEREG?') echo "+CEREG: 3,\$(cat "$W/cereg" 2>/dev/null || echo 1),\"5103\",\"013DE502\",7"; echo OK ;;
*) echo OK ;;
esac
EOF
chmod +x "$W/at"
export FLIP_IMS_VBIN=$W/vbin FLIP_IMS_RUN="" FLIP_IMS_SOCKRUN=$H/android-init-socket \
  FLIP_IMS_SOCKDIR=$W/sock FLIP_IMS_RADIODIR=$W/radio FLIP_ANDROID_PROPS=$W/props \
  FLIP_IMS_STATE=$W/run FLIP_IMS_LOG=$W/log FLIP_AT=$W/at FLIP_IMS_POLL=0.3 \
  FLIP_IMS_READY_FALLBACK=2 FLIP_MODEM_SOCK=$W/modem.sock
touch "$W/props"
running() { c=0; for n in volte_imsm_93 volte_stack volte_ua volte_imcb; do [ -f "$W/run/$n.pid" ] && kill -0 "$(cat "$W/run/$n.pid")" 2>/dev/null && c=$((c+1)); done; echo $c; }

# 1. start: volte_md_status runs, stack waits for ready
sh "$H/flip-ims" start
sleep 1
ok "$(running)" 0 "stack not started before vendor.volte_md_status=ready"
ok "$([ -s "$W/run/volte_md_status.pid" ] && echo yes)" yes "volte_md_status started"
# 2. ready -> all four + init sockets + AT sequence
echo vendor.volte_md_status=ready >> "$W/props"
waitfor '[ "$(running)" = 4 ] && grep -q "AT+EIMS=1" "$W/atlog" 2>/dev/null'
ok "$(running)" 4 "ready starts volte_imsm_93/stack/ua/imcb"
ok "$(tr '\n' ' ' < "$W/state/volte_imcb.env")" "ANDROID_SOCKET_volte_imsa1 True ANDROID_SOCKET_volte_imsa2 True ANDROID_SOCKET_volte_ut True " "imcb gets 3 inherited init sockets"
ok "$(cat "$W/state/volte_stack.env")" "ANDROID_SOCKET_volte_stack True" "volte_stack socket"
ok "$(cat "$W/state/volte_ua.env")" "ANDROID_SOCKET_volte_ua True" "volte_ua socket"
ok "$(stat -c %a "$W/sock/volte_imsa1")" 660 "socket mode 660 like init"
ok "$(grep -E '^AT\+(ECFGSET|CIREG|CIREP|EIMSESS|EIMSCFG|EIMSVOLTE|EIMS)' "$W/atlog" | tr '\n' '|')" \
   'AT+EIMSPDN="onoff",1|AT+ECFGSET="mtk_ct_volte_support","1"|AT+CIREG=2|AT+CIREP=1|AT+ECFGSET="report_eimsreginfo_urc","1"|AT+EIMSESS=1|AT+EIMSCFG=1,0,0,0,1,1|AT+EIMSVOLTE=1|AT+EIMS=1|' \
   "stock RIL AT order, EIMS=1 last"
ok "$(grep -c 'EIMSPDN' "$W/atlog")" 1 "enables stock IMS bearer notification handshake"
sh "$H/flip-ims" wait-ready
ok "$([ -f "$W/run/configured" ] && echo yes)" yes "ready marker follows complete IMS configuration"
ok "$(grep -c 'AT+EFUN=0' "$W/atlog")" 0 "registered: no re-attach"
# 3. reset -> stop + rm ptty*ims
echo vendor.volte_md_status=reset >> "$W/props"
waitfor '[ "$(running)" = 0 ]'
ok "$(running)" 0 "reset stops the stack"
ok "$([ -f "$W/run/configured" ] && echo yes || echo no)" no "reset clears readiness marker"
ok "$([ -e "$W/radio/pttyims" ] && echo yes || echo no)" no "reset removes /dev/radio/pttyims"
# 4. ready again with a denied registration -> restart + AT again + one re-attach
: > "$W/atlog"; echo 3 > "$W/cereg"
echo vendor.volte_md_status=ready >> "$W/props"
waitfor 'grep -q "AT+EFUN=1" "$W/atlog" 2>/dev/null'
ok "$(running)" 4 "ready again restarts the stack"
ok "$(grep -cE '^AT\+EFUN=(0|1)$' "$W/atlog")" 2 "denied after enable: one EFUN 0->1 re-attach (stock radio power)"
# 5. a daemon dies -> whole stack restarted
old=$(cat "$W/run/volte_imcb.pid"); kill "$(cat "$W/run/volte_ua.pid")"
waitfor '[ "$(cat "$W/run/volte_imcb.pid" 2>/dev/null)" != "$old" ] && [ "$(running)" = 4 ]'
ok "$(running)" 4 "dead volte_ua -> stack restarted"
ok "$([ "$(cat "$W/run/volte_imcb.pid")" != "$old" ] && echo restarted)" restarted "siblings restarted too (like the ready trigger)"
# 6. stop
sh "$H/flip-ims" stop
ok "$(running)" 0 "stop"
# 7. volte_md_status silent but modem frontend up -> fallback start
rm -f "${W:?}/props" "${W:?}"/run/*.pid; touch "$W/props"
python3 -c "import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])" "$W/modem.sock"
sh "$H/flip-ims" start
waitfor '[ "$(running)" = 4 ]'
ok "$(running)" 4 "silent volte_md_status: fallback starts the stack once the modem is up"
sh "$H/flip-ims" stop
echo "passed $pass, failed $fail"
[ "$fail" -eq 0 ]
