#!/usr/bin/env python3
"""Interactive host-side DROK + MT6357 telemetry correlation logger.

Works with both native Linux (Kernel #90+) and stock 4.14.186 over ADB.
Prompts the operator for manual DROK voltage/current readings, collects
paired ISENSE/BATADC bursts + FGADC/battery/charger_hw telemetry, and
exports both CSV and human-readable logs.
"""
import argparse
import csv
import datetime
import math
import subprocess
import sys

DEVICE_SCRIPT = r"""
perl -e '
use strict; use warnings;
my $n = 32;
my $scale_p = "/sys/bus/iio/devices/iio:device0/in_voltage0_scale";
if (-e $scale_p) {
  open my $sf, "<", $scale_p; my $scale = <$sf>; chomp $scale; close $sf;
  sub rd { open my $f, "<", $_[0] or return ""; my $v = <$f>; close $f; chomp $v; return $v; }
  my ($sb, $si, $sd, @d) = (0, 0, 0);
  for (1..$n) {
    my $b = rd("/sys/bus/iio/devices/iio:device0/in_voltage0_raw") * $scale;
    my $i = rd("/sys/bus/iio/devices/iio:device0/in_voltage1_raw") * $scale;
    my $dv = $i - $b;
    $sb += $b; $si += $i; $sd += $dv; push @d, $dv;
  }
  my $mean = $sd / $n;
  my $var = 0; $var += ($_ - $mean)**2 for @d;
  printf "iio_bat_mv=%.3f\niio_isense_mv=%.3f\niio_dv_mv=%.3f\niio_dv_sd_mv=%.3f\niio_ichg_56mo_ma=%.2f\n",
    $sb/$n, $si/$n, $mean, sqrt($var/$n), $mean*1000/56.0;
}
for my $p (qw(capacity voltage_now current_now temp status)) {
  my $f = "/sys/class/power_supply/battery/$p";
  if (-e $f) { open my $fh, "<", $f; my $v = <$fh>; chomp $v; close $fh; print "ps_$p=$v\n"; }
}
my $base = "/sys/devices/platform/1000d000.pmic-wrapper/1000d000.pmic-wrapper:pmic/mt6357-battery";
if (-d $base) {
  for my $fn (qw(fg_snapshot charger_hw vendor_linear_shadow)) {
    open my $fh, "<", "$base/$fn" or next;
    while (<$fh>) { chomp; print "$fn\_$_\n" if /=/; }
    close $fh;
  }
}
'
"""


def sample_device():
    out = subprocess.check_output(
        ["adb", "shell", DEVICE_SCRIPT], text=True, timeout=15
    )
    data = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def main():
    ap = argparse.ArgumentParser(description="Correlate manual DROK readings with Vortex V3 telemetry.")
    ap.add_argument("-o", "--out-prefix", default="artifacts/vortex-v3/charging-mode/charge-correlate",
                    help="Output prefix for .csv and .log files")
    args = ap.parse_args()

    ts_tag = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    csv_path = f"{args.out_prefix}-{ts_tag}.csv"
    log_path = f"{args.out_prefix}-{ts_tag}.log"

    fields = [
        "timestamp", "label", "drok_v", "drok_a",
        "ps_status", "ps_capacity", "ps_voltage_now", "ps_current_now", "ps_temp",
        "iio_bat_mv", "iio_isense_mv", "iio_dv_mv", "iio_dv_sd_mv", "iio_ichg_56mo_ma",
        "fg_snapshot_cic2_ua", "fg_snapshot_car_uah", "fg_snapshot_nter",
        "charger_hw_charger_enabled", "charger_hw_watchdog_enabled",
        "charger_hw_hw_shutdown_fault",
        "vendor_linear_shadow_state", "vendor_linear_shadow_jeita_zone",
        "vendor_linear_shadow_actual_hw_authorized",
    ]

    print(f"Logging to {csv_path} and {log_path}")
    print("Enter DROK readings as '<volts> <amps> [label]' or 'q' / Ctrl-C to finish.")

    with open(csv_path, "w", newline="") as cf, open(log_path, "w") as lf:
        writer = csv.DictWriter(cf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        try:
            while True:
                raw = input("DROK (V A [label])> ").strip()
                if not raw or raw.lower() in ("q", "quit", "exit"):
                    break
                parts = raw.split(None, 2)
                if len(parts) < 2:
                    print("Need at least: <volts> <amps> [label]")
                    continue
                drok_v, drok_a = parts[0], parts[1]
                label = parts[2] if len(parts) > 2 else "sample"
                now = datetime.datetime.now().isoformat(timespec="seconds")
                dev = sample_device()
                row = {"timestamp": now, "label": label, "drok_v": drok_v, "drok_a": drok_a}
                row.update(dev)
                writer.writerow(row)
                cf.flush()
                summary = (
                    f"[{now}] {label}: DROK={drok_v}V/{drok_a}A | "
                    f"status={dev.get('ps_status','?')} Vbat={dev.get('ps_voltage_now','?')}uV "
                    f"Ibat={dev.get('ps_current_now','?')}uA T={dev.get('ps_temp','?')} | "
                    f"ISN-BAT={dev.get('iio_dv_mv','?')}mV (sd={dev.get('iio_dv_sd_mv','?')}mV, "
                    f"eq={dev.get('iio_ichg_56mo_ma','?')}mA) CHR_EN={dev.get('charger_hw_charger_enabled','?')}"
                )
                print(summary)
                lf.write(summary + "\n")
                lf.flush()
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled by operator.")
    print(f"Saved: {csv_path} and {log_path}")


if __name__ == "__main__":
    main()
