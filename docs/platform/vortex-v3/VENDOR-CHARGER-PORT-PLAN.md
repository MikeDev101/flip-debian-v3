# Vortex V3 — Phase B Vendor Charging Port Feasibility & Plan

## 1. Provenance & Licensing
- **Source**: `~/Documents/VORTEXV3_LINUX/sources/mtk-vendor-4.14`:
  - `mt6357_charger.c` (GPL-2.0, Copyright 2017 MediaTek Inc.)
  - `drivers/power/supply/mediatek/charger/mtk_linear_charging.c` (GPL-2.0, ~450 lines)
  - `drivers/misc/mediatek/pmic/mtk_battery_adc_intf.c` (GPL-2.0, `R_CHARGER_SENSE = 56 mΩ`)
- **Board DTS (`vendor-live.dts` `/charger`)**:
  - `algorithm_name = "LinearCharging"`
  - `battery_cv = 4400000 µV` (4.400 V), `min_charger_voltage = 4600000 µV` (4.60 V), `max_charger_voltage = 6500000 µV` (6.50 V)
  - `usb_charger_current_unconfigured = 70000 µA`, `usb_charger_current_configured = 500000 µA` (clamped by `CS_VTH` to 450 mA)
  - JEITA thresholds: `T0=0°C`, `T1=0°C`, `T2=10°C` (+6°C hyst), `T3=45°C` (−6°C hyst), `T4=50°C` (−3°C hyst)

## 2. Mainline 6.18.67 Porting Strategy
- **Hardware layer (`mt6357_charger.c` → `mt6357-battery.c`)**:
  - All `pmic_set_register_value()` / `pmic_get_register_value()` calls map 1:1 to our existing `regmap` and audited `mt6357_chr_hw_arm_and_enable_seq()` / `mt6357_chr_hw_disable_seq()`.
  - All ADC reads (`BATADC`, `ISENSE`, `VCDT`, `BAT_TEMP`) map 1:1 to our existing mainline IIO channels (`mt6359-auxadc`).
- **Policy layer (`mtk_linear_charging.c` → isolated host-testable header `mt6357-vendor-linear.h`)**:
  - Port the proven 3-state linear charging loop (`CHR_CC → CHR_TOPOFF → CHR_BATFULL`), 10-second cycle (9 s charge / 1 s unloaded `VBAT` check for `CC → TOPOFF`), JEITA temperature-band CV/current derating, 32 s `CHRWDT` kick, and safety timer directly into a pure-C header shared between kernel and host equivalence tests.
  - Keep existing `hw_charge_authorized` default-disabled gate, `hw_shutdown_fault` latch, and native FGADC SOC estimator intact.

## 3. What Direct Porting Resolves vs. What Still Requires Hardware Verification
- **Resolved by behavioral equivalence**: exact register ordering (`CSDAC_MODE → CS_EN → ULC_DET_EN → HWCV_EN → VBAT_CV_EN → CSDAC_EN → CHR_EN`), 9 s / 1 s unloaded-VBAT topoff cadence, JEITA hysteresis, and `CS_VTH`/`VBAT_CV_VTH` table mapping.
- **Still requires hardware regression**: live active regulation under native 6.18.67, autonomous 32 s `CHRWDT` pass-FET cutoff without AP intervention, and independent battery-terminal protection (physically unavailable on this unit).
