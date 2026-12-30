#!/usr/bin/env python3
"""Read-only 0.5 s synchronized telemetry monitor for Vortex V3 Phase B lifecycle validation.

Strictly observational: never modifies charge_supervised_auth_sec or charger registers.
Logs timestamp-correlated CHR_EN, CHRWDT_EN, policy state, request_unloaded_pulse,
ISENSE-BATADC, FG_CIC2, VBAT, VBUS, temperature, and SOC to CSV.
"""

import argparse
import csv
import subprocess
import sys
import time

ADB_CMD = (
    "bat=/sys/class/power_supply/battery; "
    "usb=/sys/class/power_supply/usb; "
    "dev=/sys/devices/platform/1000d000.pwrap/1000d000.pwrap:mt6357/mt6357-battery; "
    "[ -d \"$dev\" ] || dev=$(find /sys/devices -maxdepth 5 -name charger_hw 2>/dev/null | head -n1 | xargs -r dirname); "
    "cat $dev/charger_hw $dev/vendor_linear_shadow $dev/fg_diag 2>/dev/null; "
    "echo ---PS---; "
    "cat $bat/voltage_now $bat/temp $bat/capacity $bat/current_now $usb/voltage_now 2>/dev/null; "
    "echo ---ADC---; "
    "iio=/sys/bus/iio/devices/iio:device0; "
    "cat $iio/in_voltage0_raw $iio/in_voltage1_raw 2>/dev/null"
)


def sample_once() -> dict:
    out = subprocess.check_output(["adb", "shell", ADB_CMD], text=True, timeout=5)
    kv = {}
    nums = []
    adc = []
    section = "kv"
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "---PS---":
            section = "ps"
            continue
        if line == "---ADC---":
            section = "adc"
            continue
        if section == "adc":
            adc.append(int(line))
        elif section == "ps":
            nums.append(int(line))
        elif "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    vbat_mv = nums[0] / 1000.0 if len(nums) > 0 else 0.0
    temp_c = nums[1] / 10.0 if len(nums) > 1 else 0.0
    cap = nums[2] if len(nums) > 2 else -1
    cic2_ma = int(kv.get("cic2_ua", nums[3] if len(nums) > 3 else 0)) / 1000.0
    vbus_mv = nums[4] / 1000.0 if len(nums) > 4 else 0.0
    # MT6357 AUXADC ch0=BATADC, ch1=ISENSE: 15-bit (0..32767), 5400 mV / 32768 = 0.16479 mV/LSB
    dv_mv = ((adc[1] - adc[0]) * 5400.0 / 32768.0) if len(adc) >= 2 else 0.0
    isense_ma = dv_mv / 0.056
    return {
        "chr_en": int(kv.get("charger_enabled", -1)),
        "wdt_en": int(kv.get("watchdog_enabled", -1)),
        "fault": int(kv.get("hw_shutdown_fault", -1)),
        "state": int(kv.get("state", -1)),
        "pulse": int(kv.get("unloaded_pulse_active", kv.get("request_unloaded_pulse", -1))),
        "k_ichg_ma": round(int(kv.get("ichg_ua", 0)) / 1000.0, 1),
        "k_valid": int(kv.get("ichg_valid", -1)),
        "full_cnt": int(kv.get("full_check_count", -1)),
        "term_acc": int(kv.get("term_sample_accum_sec", -1)),
        "reset_rsn": int(kv.get("last_term_reset_reason", -1)),
        "isense_mv": round(dv_mv, 3),
        "isense_ma": round(isense_ma, 1),
        "cic2_ma": round(cic2_ma, 1),
        "vbat_mv": round(vbat_mv, 1),
        "vbus_mv": round(vbus_mv, 1),
        "temp_c": round(temp_c, 1),
        "cap": cap,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only 0.5 s Phase B charging lifecycle monitor")
    ap.add_argument("--duration", type=float, default=35.0, help="Capture duration in seconds")
    ap.add_argument("--interval", type=float, default=0.5, help="Sample interval in seconds")
    ap.add_argument("--out", required=True, help="Output CSV path")
    args = ap.parse_args()

    fields = [
        "t_s", "chr_en", "wdt_en", "fault", "state", "pulse",
        "k_ichg_ma", "k_valid", "full_cnt", "term_acc", "reset_rsn",
        "isense_mv", "isense_ma", "cic2_ma", "vbat_mv", "vbus_mv", "temp_c", "cap",
    ]
    t0 = time.monotonic()
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        while True:
            t_rel = round(time.monotonic() - t0, 2)
            if t_rel > args.duration:
                break
            try:
                row = sample_once()
                row["t_s"] = t_rel
                w.writerow(row)
                f.flush()
                alert = ""
                if row["fault"] != 0 or row["vbat_mv"] > 4450.0 or row["temp_c"] >= 45.0:
                    alert = " [ABORT THRESHOLD]"
                print(
                    f"t={t_rel:5.2f}s CHR={row['chr_en']} WDT={row['wdt_en']} st={row['state']} "
                    f"pls={row['pulse']} kI={row['k_ichg_ma']:+6.1f}mA(v={row['k_valid']},c={row['full_cnt']},r={row['reset_rsn']}) "
                    f"I_net={row['cic2_ma']:+6.1f}mA VBAT={row['vbat_mv']:.1f}mV T={row['temp_c']:.1f}C{alert}",
                    flush=True,
                )
            except Exception as e:
                print(f"t={t_rel:5.2f}s ERROR: {e}", file=sys.stderr, flush=True)
            sleep_s = args.interval - ((time.monotonic() - t0) - t_rel)
            if sleep_s > 0:
                time.sleep(sleep_s)
    print(f"Saved lifecycle telemetry to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
