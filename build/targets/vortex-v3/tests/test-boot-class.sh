#!/usr/bin/env bash
# Host test for initramfs/vortex-boot-class: which way each command line boots. Runs with busybox sh when installed,
# else with the computer's sh. No phone needed.
set -euo pipefail
HERE="$(dirname "$(realpath "$0")")"
CLASS="$HERE/../initramfs/vortex-boot-class"
SH=sh
command -v busybox >/dev/null && SH="busybox sh"
fail=0

check() {	# KEY EXPECTED CMDLINE
	got=$(VORTEX_KEY_HELD=$1 $SH -c '. "$1"; vortex_boot_class "$2"' sh "$CLASS" "$3")
	if [ "$got" = "$2" ]; then
		echo "ok   $2  <- $3"
	else
		echo "FAIL expected '$2', got '$got'  <- $3"
		fail=1
	fi
}

base="console=tty0 vortex.arm64_emmc=1"
# Before this change, unchanged
check 0 "normal default"                 "$base"
check 0 "recovery explicit"              "$base vortex.recovery=1"
check 0 "recovery explicit"              "$base androidboot.bootmode=recovery"
check 1 "recovery key"                   "$base androidboot.force_normal_boot=1"
check 0 "recovery bootreason-lk_crash"   "$base androidboot.bootreason=lk_crash"
check 0 "normal default"                 "$base androidboot.bootreason=power_key androidboot.force_normal_boot=1"
check 0 "recovery bootreason-reboot"     "$base androidboot.bootreason=reboot"
# The 2026-12-18 charging-origin boot: USB alone does not select charging-only mode
check 0 "normal usb-power-on-not-routed" "$base androidboot.bootreason=usb androidboot.force_normal_boot=1 vortex_ccci.lk_info=0x9fff0000,0xac0,20,3"
# Charging-only
check 0 "charger manual"                 "$base vortex.charger=1"
check 0 "charger lk-mode-charger"        "$base androidboot.mode=charger androidboot.bootreason=usb androidboot.force_normal_boot=1"
check 0 "charger lk-mode-charger"        "$base androidboot.mode=charger androidboot.bootreason=usb"
check 0 "charger lk-bootmode-8"          "$base vortex.lk_bootmode=8 androidboot.bootreason=usb"
check 0 "charger lk-bootmode-9"          "$base androidboot.bootmode=9"
check 0 "normal default"                 "$base vortex.lk_bootmode=0"
check 0 "normal default"                 "$base vortex.lk_bootmode=80"
# What wins over charging-only
check 0 "recovery explicit"              "$base vortex.recovery=1 androidboot.mode=charger"
check 1 "recovery key"                   "$base androidboot.mode=charger"
check 0 "recovery bootreason-kernel_panic" "$base androidboot.mode=charger androidboot.bootreason=kernel_panic"
check 0 "normal usb-power-on-not-routed" "$base vortex.charger=0 androidboot.mode=charger androidboot.bootreason=usb androidboot.force_normal_boot=1"
# Look-alike tokens do not count
check 0 "normal default"                 "$base xandroidboot.mode=charger vortex.charger=10"

lk() {	# EXPECTED CMDLINE
	got=$($SH -c '. "$1"; vortex_lk_charging "$2"' sh "$CLASS" "$2")
	[ "$got" = "$1" ] && echo "ok   lk_charging=$1  <- $2" || { echo "FAIL lk_charging expected $1, got $got  <- $2"; fail=1; }
}
lk 1 "$base vortex.charger=0 androidboot.mode=charger"
lk 1 "$base vortex.lk_bootmode=9"
lk 0 "$base androidboot.bootreason=usb androidboot.force_normal_boot=1"
lk 0 "$base vortex.lk_bootmode=80"

[ "$fail" = 0 ] && echo "PASS: boot classes" || { echo "FAIL: boot classes"; exit 1; }
