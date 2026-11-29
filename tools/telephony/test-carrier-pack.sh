#!/bin/bash
# Host tests for flip-carrier-pack with a fake modem. The fake modem's ESBP
# becomes whatever SBP /run/android-props held when the (fake) reset happened,
# mimicking the legacy ccci_mdinit flow reading ro.vendor.mtk_md_sbp_custom_value
# (project_sbp) at modem boot.
set -u
H=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
pass=0; fail=0
ok() { if [ "$1" = "$2" ]; then pass=$((pass+1)); echo "ok   - $3"; else fail=$((fail+1)); echo "FAIL - $3 (got '$1' want '$2')"; fi; }

cat > "$W/fake-at" <<'EOF'
#!/bin/sh
case "$1" in
AT+CIMI) [ -s "$FAKE/imsi" ] && { cat "$FAKE/imsi"; echo OK; } || echo "+CME ERROR: 10" ;;
AT+ESBP\?) echo "+ESBP: $(cat "$FAKE/esbp"),65535,\"x\",\"y\""; echo OK ;;
*) echo OK ;;
esac
EOF
cat > "$W/fake-reset" <<'EOF'
#!/bin/sh
echo reset >> "$FAKE/resets"
[ -e "$FAKE/reset-broken" ] && exit 0
# like ccci_mdinit F1: project property (unless FAKE_IGNORE_PROP models the real
# phone, where it is not seen) > CXP_SBP file contents
v=""
[ -z "${FAKE_IGNORE_PROP:-}" ] && v=$(sed -n 's/^ro.vendor.mtk_md_sbp_custom_value=//p' "$FLIP_ANDROID_PROPS" | tail -1)
[ "$v" = 0 ] && v=""
if [ -z "$v" ] && [ -f "$FLIP_CXP_SBP" ]; then
	raw=$(cat "$FLIP_CXP_SBP")
	case "$raw" in *[!0-9]*|"") v=0 ;; *) v=$(echo "$raw" | sed 's/^0*//'); v=${v:-0} ;; esac
fi
[ -n "$v" ] && echo "$v" > "$FAKE/esbp"
EOF
chmod +x "$W/fake-at" "$W/fake-reset"

reset_env() {
	rm -rf "$W/f"; mkdir -p "$W/f"
	export FAKE=$W/f FLIP_CARRIER_DATA=$H/data FLIP_CARRIER_PACK=$W/f/pack.props \
		FLIP_CARRIER_STATE=$W/f/state FLIP_ANDROID_PROPS=$W/f/android-props \
		FLIP_AT="$W/fake-at" FLIP_MD_RESET="$W/fake-reset" FLIP_RESTART_WAIT=6 FLIP_MAX_RESTARTS=1 \
		FLIP_CXP_SBP=$W/f/CXP_SBP FLIP_CXP_BACKUP=$W/f/CXP_SBP.orig
	unset FAKE_IGNORE_PROP
	echo 8 > "$FAKE/esbp"
}
run() { sh "$H/flip-carrier-pack" "$@" >/dev/null 2>&1; echo $?; }
resets() { if [ -f "$FAKE/resets" ]; then wc -l < "$FAKE/resets" | tr -d ' '; else echo 0; fi; }

# 1. Verizon-family SIM on a T-Mobile-booted modem: persist, load, one reset, sbp 12
reset_env; echo 311480123456789 > "$FAKE/imsi"
ok "$(run check)" 0 "311480 switch succeeds"
ok "$(cat "$FAKE/esbp")" 12 "modem now on sbp 12"
ok "$(resets)" 1 "exactly one modem reset"
ok "$(grep -c '^persist.vendor.operator.optr=OP12$' "$FLIP_CARRIER_PACK")" 1 "OP12 pack persisted"
ok "$(grep -c '^persist.vendor.vzw_device_type=3$' "$FLIP_ANDROID_PROPS")" 1 "OP12 props loaded for ccci_mdinit"
# 2. idempotent
ok "$(run check)" 0 "second check is a no-op"
ok "$(resets)" 1 "no extra reset"
run load >/dev/null
ok "$(grep -c '^ro.vendor.mtk_md_sbp_custom_value=' "$FLIP_ANDROID_PROPS")" 1 "load does not duplicate"

# 3. reset that does not take effect: bounded, never loops
reset_env; echo 311480123456789 > "$FAKE/imsi"; touch "$FAKE/reset-broken"
ok "$(run check)" 6 "ineffective reset reported"
ok "$(run check)" 4 "budget exhausted: refuses to reset again"
ok "$(run check)" 4 "still refuses"
ok "$(resets)" 1 "only one reset ever"

# 4. SIM not readable yet
reset_env
ok "$(run check)" 3 "unreadable SIM -> retry later"
ok "$([ -e "$FLIP_CARRIER_PACK" ] && echo yes || echo no)" no "nothing persisted"
ok "$(resets)" 0 "no reset"

# 5. pack not shipped on this firmware (OP15) and unknown MCC/MNC: stock getRefinedOperator -> OP00, SBP 0
reset_env; printf 08 > "$FLIP_CXP_SBP"; echo 234101234567890 > "$FAKE/imsi"
ok "$(run check)" 0 "unshipped pack: switches to OP00 like stock"
ok "$(cat "$FLIP_CXP_SBP")" 00 "CXP_SBP 00 (open market)"
ok "$(cat "$FAKE/esbp")" 0 "modem on SBP 0"
ok "$(grep -c '^persist.vendor.operator.optr=$' "$FLIP_CARRIER_PACK")" 1 "OP00 property set persisted"
reset_env; printf 08 > "$FLIP_CXP_SBP"; echo 999991234567890 > "$FAKE/imsi"
ok "$(run check)" 0 "unknown SIM: OP00 too"
ok "$(cat "$FAKE/esbp")" 0 "unknown SIM on SBP 0"

# 6. T-Mobile SIM on a sbp-8 modem: nothing to do
reset_env; echo 310260123456789 > "$FAKE/imsi"
ok "$(run check)" 0 "T-Mobile SIM already matches"
ok "$(resets)" 0 "no reset when already matching"

# 7. SIM swap after a successful switch: new SIM gets its own budget
reset_env; echo 311480123456789 > "$FAKE/imsi"; run check >/dev/null
echo 310260123456789 > "$FAKE/imsi"
ok "$(run check)" 0 "swap back to T-Mobile SIM switches"
ok "$(cat "$FAKE/esbp")" 8 "modem back on sbp 8"
ok "$(resets)" 2 "one reset per SIM change"

# 8. REAL PHONE MODEL: property ignored by ccci_mdinit; CXP_SBP file is the lever
reset_env; export FAKE_IGNORE_PROP=1; printf 08 > "$FLIP_CXP_SBP"; echo 311480123456789 > "$FAKE/imsi"
ok "$(run check)" 0 "real-phone model: 311480 switch succeeds via CXP_SBP"
ok "$(cat "$FLIP_CXP_SBP")" 12 "CXP_SBP now 12"
ok "$(wc -c < "$FLIP_CXP_SBP" | tr -d ' ')" 2 "CXP_SBP has no newline (parser would read 0)"
ok "$(cat "$FLIP_CXP_BACKUP")" 08 "factory CXP_SBP backed up"
ok "$(cat "$FAKE/esbp")" 12 "modem on sbp 12"
ok "$(run check)" 0 "idempotent"
ok "$(resets)" 1 "still one reset"

# 9. swap Verizon -> SIM without a shipped pack: OP00 / SBP 0 as stock (not the factory value)
echo 234101234567890 > "$FAKE/imsi"
ok "$(run check)" 0 "no-pack SIM after Verizon switches to OP00"
ok "$(cat "$FLIP_CXP_SBP")" 00 "CXP_SBP 00"
ok "$(cat "$FAKE/esbp")" 0 "modem on SBP 0"
ok "$(grep -c '^persist.vendor.operator.optr=OP12' "$FLIP_CARRIER_PACK")" 0 "previous OP12 pack replaced"
ok "$(cat "$FLIP_CXP_BACKUP")" 08 "backup never overwritten"
ok "$(resets)" 2 "one reset for the swap"

# 10. nvdata not mounted: properties only, no crash
reset_env; echo 311480123456789 > "$FAKE/imsi"
ok "$(run check)" 0 "no CXP_SBP file: property method still works"
ok "$([ -e "$FLIP_CXP_BACKUP" ] && echo yes || echo no)" no "no backup invented"

# 11. FLIP_CXP_WRITE=0 leaves nvdata alone
reset_env; printf 08 > "$FLIP_CXP_SBP"; echo 311480123456789 > "$FAKE/imsi"
FLIP_CXP_WRITE=0 run check >/dev/null
ok "$(cat "$FLIP_CXP_SBP")" 08 "CXP_SBP untouched when disabled"

# 12. sweep: every operator_map range start + unknowns -> exactly one pack and one SBP line, never empty
bad=0; n=0
for m in $(cut -d, -f1 "$H/data/operator_map_list.txt" | tr -d ' ') 99999 00101 46000 26201; do
	n=$((n+1))
	out=$(FLIP_CARRIER_DATA=$H/data sh "$H/flip-carrier-pack" select "$m" 2>/dev/null)
	c=$(printf '%s\n' "$out" | grep -c '^ro.vendor.mtk_md_sbp_custom_value=[0-9][0-9]*$')
	[ "$c" = 1 ] || { bad=$((bad+1)); echo "  sweep fail: $m"; }
done
ok "$bad" 0 "sweep of $n operators: one SBP each"

echo "passed $pass, failed $fail"
[ "$fail" -eq 0 ]
