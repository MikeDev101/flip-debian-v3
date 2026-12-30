# Vortex V3 — Phase B Active Charging Readiness & Electrical Validation Plan

## 1. Already Verified (Hardware & Host)

- **PMIC charger configuration & readback** (`mt6357-battery.c`): current selector 15 (70 mA), CV selector 3 (4.10 V), VBAT OV 4.20 V, VBUS OV 6.00 V, software VBUS window 4.60–5.50 V, watchdog timeout selector 3, `CHR_EN=0`.
- **USB source qualification & generation tracking**: rejects stale USB sessions, enforces 400 mA diagnostic reserve + 70 mA limit.
- **Hardware watchdog interrupt**: IRQ 58 verified in disabled mode (~4 ms recovery).
- **Charging FSM & shadow mode**: 13 host assertions passing (`test-charge-policy.c`), elapsed-time termination debounce, `SAFETY_TIMEOUT` latched across USB source resets, valid-only VBUS disconnect reset, read-only `charge_fsm_shadow` verified on hardware.
- **Battery telemetry & SOC**: `voltage_now`, `current_now` (`FG_CIC2` / `CAR` internally consistent to 0.20%), `temp`, `present`, standard `capacity` verified.

## 2. Exact Remaining Prerequisites Before Enabling Active Charging

1. **Physical battery specification confirmation**: Read the printed ratings directly from the physical Vortex V3 battery cell (nominal voltage, max charging voltage / CV, capacity in mAh, max charge current) — do not rely solely on vendor DTS values (4.40 V CV / 500 mA USB).
2. **Independent USB input-current measurement**: An inline USB power meter with ≤ 10 mA resolution (or a current-limited bench power supply). The owner's existing 0.1 A power bank is useful for coarse checks but cannot independently verify a 70 mA charging limit.
3. **Active-current hardware cutoff test**: Under a current-limited 5 V source (e.g., 500 mA max), enable the conservative 70 mA / 4.10 V profile briefly and verify that:
   - Measured USB input current increases by ~70 mA and `FG_CIC2` shifts positive/less negative.
   - Clearing `MT6357_CHR_EN` immediately drops charging current to 0 mA.
   - Watchdog expiry (without refresh) independently terminates live charging current in hardware.

## 3. Battery Continuity While Charging Remains Disabled

- Current battery is ~54% (~3.95 V, ~27°C, ~−0.5–0.8 W awake, ~3–4 hours awake runtime remaining).
- At or below 25%, immediately stop development and transition to the known-good vendor recharge image. The mandatory policy in section 12 supersedes the former 15% threshold.


## 4. DROK External Supply Baseline (2026-12-14, `charger_enabled=0`)

- **DROK B078Q1624B**: `5.09 V`, `0.00 A` (USB input draw < 10 mA resolution while `CHR_EN=0`; phone `vbus_uv = 5.106 V`).
- **Battery-side discharge** (`drok-disabled-baseline.csv`): `−83.5 mA` (`−0.32 W`) idle (backlights off), `−180.0 mA` (`−0.69 W`) under 2-core CPU load; battery supplies virtually all awake system load when `CHR_EN=0`.
- **MT6357 linear charger regulation** (`vendor-mt6357-charger.c` lines 217–242):
  - Enable sequence: program `CS_VTH` & `VBAT_CV_VTH` → `CS_EN=1` → `HWCV_EN=1` → `VBAT_CV_EN=1` → `CHR_EN=1`.
  - Disable sequence: `HWCV_EN=0` → `CHR_EN=0`.
  - Because MT6357 is a linear pass-FET charger, enabling `70 mA` while awake (`−83.5 mA` system load) is expected to draw ~`0.07 A` on the DROK and shift net battery current from `−83.5 mA` toward `~−13.5 mA` (still discharging slightly, zero overcharge risk).
- **Equipment note**: DROK CC-mode voltage sag can drop `VBUS` below the 4.60 V software qualification floor, which safely triggers `MT6357_BLOCK_VBUS` and disables charging. Physical battery label specifications remain pending confirmation before enabling active charging.


## 5. Confirmed Physical Battery Specifications & Reconfigured 0.50 A DROK Rig

- **Physical battery label** (supplied 2026-12-11): `Vortex PC453047 - 1000mAh 3.85Wh 3.85V` (nominal 3.85 V, rated 1000 mAh / 3.85 Wh; stock firmware uses 4.40 V CV / 450 mA; diagnostic 70 mA = 0.07C, diagnostic CV = 4.10 V).
- **Reconfigured DROK rig**: `5.10 V` no-load, `4.70 V ± 0.04 V` at `0.50 A ± 0.02 A` CC limit, physically isolated host VBUS, common ground + shielded twisted-pair USB data.
- **Software protection preserved**: 4.60 V VBUS undervoltage floor retained; active physical charging remains disabled (`CHR_EN=0`) until independent hardware cutoff is validated.


## 6. Archived Pre-Active-Charging Baseline & Permanent Physical Constraint (2026-12-14)

- **Baseline checkpoint**: Kernel #86 (`vortex-v3-charge-shadow-auth-v1.img`, SHA-256 `867cdfb321c9135a5bc96c056f9edfa3c36f0c36f60dcd8cf26a9f7789ef931a`, commit `30c9f7e8`).
  - Verified: 22 charging FSM & fault assertions, live shadow authorization (`IDLE → CHARGING → IDLE`), suspend authorization expiry (`flash86-suspend-auth-expiry.log`), 0.50 A / 5.10 V DROK rig, `PC453047` specs, inherited boot-splash charger disable.
  - Unverified: active battery-side regulation and active hardware cutoff (active charging remains disabled, `CHR_EN=0`).
- **Permanent physical hardware constraint**: The Vortex V3 battery terminals have previously sustained damage/repairs and have less than credit-card clearance. **Do not** request or attempt battery-terminal probes, interposers, or soldering.
- **Available non-invasive instrumentation**: DROK 5.10 V / 0.50 A ± 0.02 A (10 mA resolution) + isolated host VBUS + MT6357 VBAT/VBUS/temp/FGADC/CIC2/CAR/NTER + register readback + stock charging baseline comparison (indirect evidence only; does not independently prove battery-side cutoff).
- **Safe battery replenishment procedure** (preserves Debian `/dev/mmcblk0p45` and all firmware partitions):
  1. Cleanly shut down native Linux: `adb shell 'sync && sudo -n poweroff'`.
  2. Replenish via the known-good stock charging environment (e.g., booting `vortex-emmc-4.14-known-good.img` or stock offline charging) without touching userdata/firmware.
  3. Restore Kernel #86 (or latest verified native kernel) to `boot_a` when resuming native Linux development.

## 7. Live Stock 4.14.186 Charging Capture & Register Comparison (2026-12-14)

Captured on the live Vortex V3 hardware running known-good vendor kernel `4.14.186` (`vortex-emmc-4.14-known-good.img`, SHA-256 `6de153b1f86efcbca5e1071dd113c3b969d1ef931f1acb3ead138408be110ddc`) connected to the 5.10 V / 0.50 A DROK USB test rig (`artifacts/vortex-v3/charging-mode/stock-414-charging-capture.log`).

### Live Stock Telemetry
- **External DROK USB supply (owner-observed)**: `5.09 V ±0.01 V`, `0.45 A ±0.01 A` (`2.29 W`), with brief periodic drops to `0.00 A`.
- **Status**: `POWER_SUPPLY_STATUS=Charging`, `USB CURRENT_MAX=500000 µA`, `VChr=5080–5109 mV`, `T=26.6–27.3 °C`.
- **Battery current**: `+210.2 mA` to `+314.9 mA` net into battery while `CHR_EN=1`; during the stock driver's 10-second open-circuit measurement pulse (`CHG_EN=0`), `Ibat = -178.5 mA` to `-223.1 mA`, `Vbat = 3831–3838 mV` (consistent with `ICHG = 450 mA` total linear pass-FET current matching the `0.45 A` DROK reading).
- **Battery voltage under charge**: `3.889 V` → `4.019 V` (actively replenishing).
- **10-second periodic interruption root cause** (`mtk_linear_charging.c` lines 284–291): Every 10 seconds, stock linear charging executes `charger_dev_enable(false); msleep(1000);` (1 s off / 9 s on) to measure unloaded `VBAT` without linear-charger IR-drop inflation before deciding `CC → TOPOFF`. The native FGADC estimator (`vortex-v3-battery-soc.h`) uses continuous `FG_CIC2` + `CAR` + IR-drop compensation and does not require periodic interruptions for SOC estimation, though a brief open-circuit check remains an option for `CC → TOPOFF` / presence verification.
- **Audited `upmu_hw.h` bitfields (now exposed in native `charger_hw` in Kernel #87)**:
  - `MT6357_CHR_CON0` (`0x0b88`): `CS_EN` = bit 4, `VBAT_OV_EN` = bit 5, `VBAT_CV_EN` = bit 7, `VCDT_HV_EN` = bit 11.
  - `MT6357_CHR_CON1` (`0x0b8a`): `CSDAC_MODE` = bit 7, `HWCV_EN` = bit 9, `ULC_DET_EN` = bit 10, `CSDAC_EN` = bit 11, `CHR_EN` = bit 12.

### Stock vs. Native MT6357 Register Comparison

| Register | Address | Stock Live Value | Stock Meaning | Native Kernel #86 | Gap / Note |
|---|---|---|---|---|---|
| `CHR_TOP_CON0` | `0x0a88` | `0x001a` | VCDT valid / status | Read-only | Matches |
| `CHR_TOP_CON3` | `0x0a8e` | `0x234e` | `VBAT_OV_VTH=4` (4.45 V), `VCDT_HV_VTH=0xd` (7.0 V), `VCDT_LV_VTH=7` | `VBAT_OV=1` (4.20 V), `VCDT_HV=11` (6.0 V) | Native is more conservative |
| `CHR_TOP_CON5` | `0x0a92` | `0x0215` | `VBAT_CV_VTH=0x15` (4.400 V) | `VBAT_CV_VTH=3` (4.100 V) | Native is more conservative |
| `CHR_CON0` | `0x0b88` | `0x0fbc` | `CS_VTH=0xc` (450 mA), `VBAT_OV_EN=1`, `VCDT_HV_EN=1`, `CS_EN=1`, `VBAT_CV_EN=1`, `HWCV_EN=1`, `CSDAC_MODE=1` | `CS_VTH=15` (70 mA), `VBAT_OV_EN=1`, `VCDT_HV_EN=1`, `CS_EN=0`, `CV_EN=0`, `HWCV_EN=0` | Native must set `CSDAC_MODE=1`, `CS_EN=1`, `VBAT_CV_EN=1`, `HWCV_EN=1` when enabling |
| `CHR_CON1` | `0x0b8a` | `0x0f84` (pulse) / `0x1f84` (active) | `CHR_EN` bit 12 toggled; `CSDAC_EN=1` | `CHR_EN=0` | Native must set `CSDAC_EN=1` before `CHR_EN=1` |
| `CHR_CON2` | `0x0b8c` | `0x000c` | `ULC_DET_EN=1` | Read-only | Native should set `ULC_DET_EN=1` on plug-in/enable |
| `CHR_CON9` | `0x0b9a` | `0x000c` (pulse) | `CHRWDT_TD=3` (32 s), `CHRWDT_EN` toggled with `CHR_EN` | `CHRWDT_TD=3` (32 s), `CHRWDT_EN=0` | Matches |

### Autonomous MT6357 PMIC Hardware Protections
- **Enabled in hardware**: `RG_VBAT_OV_EN=1` (hardware VBAT overvoltage comparator + `RGS_VBAT_OV_DET`), `RG_VCDT_HV_EN=1` (hardware VBUS overvoltage comparator + `INT_VCDT_HV_DET`), `RG_HWCV_EN=1` + `RG_VBAT_CV_EN=1` (hardware constant-voltage loop), `RG_CHRWDT_EN=1` + `RG_CHRWDT_TD=3` (32 s hardware watchdog + `INT_WATCHDOG` IRQ 58).
- **What can be validated non-invasively**:
  - Stock vs. native register parity (completed above).
  - External DROK USB current (10 mA resolution) correlated with FGADC `CURRENT_NOW` / `FG_CIC2` / `CAR` / `NTER` during active charging.
  - Native `CHR_EN` enable/disable and watchdog-expiry current drop observed simultaneously on the DROK ammeter and FGADC telemetry (if/when a bounded 70 mA / 4.10 V diagnostic test is explicitly authorized).
- **What remains independently unverified (due to permanent battery-terminal constraint)**:
  - Direct battery-terminal voltage/current measurement independent of the MT6357 PMIC.
  - Independent hardware VBAT OVP / HWCV cutoff under a simulated overvoltage fault (cannot safely inject >4.4 V into the live lithium-ion cell).
  - Independent cell-level protection PCB (PCM) overcharge/overcurrent trip thresholds.

## 8. Final Kernel #89 Baseline & Non-Invasive Validation Procedure (2026-12-14)

- **Archived baseline**: Kernel #89 (`artifacts/vortex-v3/charging-mode/vortex-v3-charge-integrated-v1.img`, SHA-256 `d58a6a56e03da92807205b380ccdf1627c604029938130c6819986bc79ea4c23`, commit `005a5064`; Kernel #88 preserved as rollback).
- **10-point activation architecture audit**: WDT 32 s armed & readback-verified before `CHR_EN=1`; fail-closed disable (`CHR_EN=0` verified before `CHRWDT_EN=0`); `hw_shutdown_fault` latch exposed in `charger_hw`; `hw_charge_authorized` default `false` and isolated from `charge_shadow_auth_sec`; partial-write rollback (12 scenarios) + WDT-arm tests + 22 FSM/fault assertions passing on host; settled idle `FG_CURRENT_OUT` (`-84.24 mA`) and `FG_CIC2` (`-84.55 mA`) agree to 0.37% (`flash88-settled-idle.log`).
- **Phase B Status (2026-12-14)**:
  - Software implementation substantially complete.
  - Disabled-mode hardware validation complete.
  - Active electrical validation pending (physical charging remains strictly disabled, `CHR_EN=0`).
- **Proposed final non-invasive electrical validation procedure (requires explicit owner authorization before enabling physical `CHR_EN=1`)**:
  1. Confirm awake idle (`VBAT < 4.00 V`, `T = 20–35 °C`, `DROK = 5.10 V / 0.00 A`, `CHR_EN=0`, `FG_CIC2 ≈ -84 mA`).
  2. Authorize bounded `70 mA` (0.07C) / `4.10 V` for ≤ 30 s: expected net battery current is slightly negative (`~-14 mA`) *assuming* hardware current regulation and awake system load remain stable, neither of which is guaranteed prior to active hardware validation.
  3. Verify simultaneously: DROK rises `0.00 A → ~0.07 A` and `FG_CIC2` shifts `+70 mA` (`-84 mA → ~-14 mA`).
  4. Verify software cutoff (`CHR_EN=0` → DROK immediately returns to `0.00 A`, `FG_CIC2 → -84 mA`).
  5. Verify autonomous 32 s hardware watchdog cutoff (withhold `CHRWDT_WR` → DROK drops autonomously to `0.00 A` at ~32 s).
- **Explicitly documented boundary**: Internal telemetry + external USB ammeter provide indirect correlation only and do not independently verify battery-terminal voltage, >4.4 V OVP fault injection, or cell-PCM trip thresholds on this unit. A separate undamaged Vortex V3 or compatible protected battery test platform would be required to establish those remaining hardware protection requirements.

## 9. Non-Invasive Physical Charger Circuit Model & Independent `ISENSE` Path (2026-12-14)

- **MT6357 Datasheet Findings**:
  - `CHR_EN` enables the linear charger pass-FET; `RG_CHRWDT_EN` enables the charger watchdog (`RG_CHRWDT_TD`: `0`=4s, `1`=8s, `2`=16s, `3`=32s) conditionally when `CHR_EN=1`; `FCHR_ENB` (Pin N4) is the hardware force-disable pin.
  - **Remaining datasheet question**: Public excerpts confirm `CHRWDT` asserts timeout status and triggers charger state-machine safety measures, but verbatim confirmation of whether `CHRWDT` expiration autonomously opens the physical pass-FET without AP intervention requires the full 253-page MT6357 Data Sheet V1.0 (pages 32, 39, 59+) or an active 32 s watchdog-expiry observation on the DROK ammeter.
- **Independent Second Hardware Current Path (`ISENSE` vs `BATSNS`) — Live on Kernel #90**:
  - Vendor formula (`mtk_battery_adc_intf.c:150-153`): `I_chg = (V_ISENSE - V_BATSNS) * 1000 / R_CHARGER_SENSE`.
  - From live stock 4.14.186 `dmesg` (`ISENSE=3842 mV`, `BATADC=3837 mV` → `I=89 mA`), `R_CHARGER_SENSE = 56 mΩ`.
  - Already live on Kernel #90 via `/sys/bus/iio/devices/iio:device0/in_voltage1_raw` (`isense`, `0.164794921 mV/LSB`) and `in_voltage0_raw` (`bat_adc`), completely independent of the low-side FGADC shunt (`FG_CURRENT_OUT` / `FG_CIC2` / `CAR`).
  - Live disabled-mode Kernel #90 readback (`CHR_EN=0`): `bat_adc = 3881.58 mV`, `isense = 3879.93 mV` (`ΔV = -1.65 mV`, zero charger conduction).
- **Physical Power Path Model**:
  - `VBUS (DROK) → MT6357 Linear Pass-FET → ISENSE (AUXADC ch1) → R_CHARGER_SENSE (56 mΩ) → BATSNS (AUXADC ch0) → [Battery (+) + System Load] → Low-side FGADC Shunt → GND`.
  - Three independent non-invasive measurement points: DROK USB input (`I_pass`), `(ISENSE - BATSNS) / 56 mΩ` (high-side pass-FET output), and `FG_CIC2`/`CAR` (net battery current `I_pass - I_sys`).
- **External USB-Side Safety Improvements**:
  - Adding a USB-side 1 mA-resolution logging power meter and/or host-controlled USB VBUS disconnect relay provides independent input-power cutoff and higher-resolution current logging without touching battery terminals (though USB-side cutoff does not prove internal PMIC watchdog cutoff).

## 10. 600-Sample `ISENSE`/`BATADC` Zero-Conduction Characterization & Manual Correlation (Kernel #90, `CHR_EN=0`, 2026-12-14)

- **Equipment limitation**: No external microcontroller, relay controller, or automated USB power-cutoff hardware is currently available; independent automatic USB input disconnection remains an open limitation. Manual DROK readings are correlated via `scripts/vortex-charge-correlate.py`.
- **600-sample `ISENSE − BATADC` characterization** (`artifacts/vortex-v3/charging-mode/flash90-isense-zero-char.log`):

| Condition | n | `BATADC` Mean | `ISENSE` Mean | `ΔV (ISENSE−BATADC)` | SD | Equivalent (56 mΩ) | `FG_CIC2` |
|---|---:|---:|---:|---:|---:|---:|---:|
| Idle (BL off) | 200 | 3867.67 mV | 3867.15 mV | **−0.523 mV** | 0.694 mV | −9.3 mA | −90.5 mA |
| 2-core CPU load | 200 | 3836.60 mV | 3836.07 mV | **−0.527 mV** | 1.088 mV | −9.4 mA | −184.2 mA |
| Inner LCD BL 128 | 200 | 3835.98 mV | 3835.40 mV | **−0.579 mV** | 0.599 mV | −10.3 mA | −184.8 mA |

- **Conclusion**: Across a 2× change in battery discharge (`−90.5 mA → −184.8 mA`, `31.7 mV` sag), the zero-conduction offset drifts by **< 0.06 mV (< 1.1 mA)**. A 16-sample mean has a standard error of `~0.15–0.27 mV` (`2.7–4.9 mA`), so a `70 mA` pass-FET conduction signal (`+3.92 mV` across `56 mΩ`) is **> 14σ above the noise floor**, establishing `ISENSE − BATADC` as a load-independent, high-side charger conduction detector.

## 11. Stock Active-Charging `ISENSE`/`BATADC` Step-Response Validation (2026-12-14)

Captured on live stock `4.14.186` (`artifacts/vortex-v3/charging-mode/stock-414-isense-step-response.csv`, 40 paired samples at 2 Hz across 2 natural 1-second charger-off intervals) with manual DROK readout **`5.09 V / 0.45 A ± 0.01 A`**:

- **Active conduction (`CHR_EN=1`, n=36)**:
  - `BATADC ≈ 4011 mV`, `ISENSE ≈ 4035 mV`, mean `ΔV = +23.7 mV` (range `+18` to `+28 mV`).
  - Offset-corrected using native zero-conduction offset (`−0.55 mV`): `ΔV_corr = +24.25 mV → +433 mA` across `56 mΩ`, agreeing with the external DROK **`450 mA ± 10 mA`** readout to within **3.8%**.
  - Simultaneous `FGADC` net battery current: `+315 mA` typical (`+307` to `+328 mA`).
- **Natural stock charger-off pulses (`CHR_EN=0`, `t = 0.00–0.51 s` & `10.18–10.69 s`)**:
  - `ΔV` drops immediately from `+23.7 mV` to `−3` to `−7 mV` (`−14/−18 mV` on the falling edge); `FGADC` drops immediately from `+315 mA` to `−175` to `−210 mA`.
- **Validated boundaries**:
  - **Proven**: Physical charger conduction observability, ~4% current-measurement agreement between DROK and `ISENSE/BATADC`, and immediate stock software cutoff response (`CHR_EN=0`).
  - **Still unverified**: Autonomous hardware watchdog (`CHRWDT`) pass-FET cutoff without AP intervention, >4.4 V VBAT OVP injection, and independent cell-PCM trip thresholds.

## 12. Mandatory Battery Management Policy (Effective 2026-12-14)

- **> 30%**: Normal development.
- **26–30%**: Low-battery warning; avoid lengthy tests or unnecessary flashing cycles.
- **≤ 25%**: Mandatory stop — terminate diagnostics, archive results, `sync`, reboot to fastboot, flash `vortex-emmc-4.14-known-good.img` for recharging, verify positive charging current, and notify the operator.
- Enforced in `scripts/vortex-flash-boot.sh` (refuses to flash when capacity is unavailable or `≤ 25%` unless `VORTEX_ALLOW_LOW_BAT_FLASH=1` is set to flash the stock recharge image).

## 13. Kernel #106 Supervised Charging Candidate & Acceptance Checkpoint (2026-12-14)

- **Archived candidate**: `artifacts/vortex-v3/charging-mode/vortex-v3-supervised-charge-v1.img` (SHA-256 `33fd4fdc9e9ec828f7134aa643ca5dd3d0735fbebacdd0e7d1c6251cdff4d6a5`, commit `93ee0f23`; Kernels #105, #104, #103 preserved as rollback).
- **Verified (disabled-mode interface)**: `charge_supervised_auth_sec` defaults to `0`, rejects `> 60` (`-EINVAL`), immediate `0` cancel, `charger_enabled=0`, `watchdog_enabled=0`, `hw_shutdown_fault=0`, `scripts/vortex-charge-correlate.py` logs `vendor_linear_shadow` + `hw_shutdown_fault`.
- **Unverified (active electrical regression — Criterion 10)**: Physical `CHR_EN=1` conduction, current regulation, and cutoff remain unverified in native Linux. Note: at `74%` / `4.107 V`, `VBAT` is above the `4.100 V` diagnostic CV cap, so absent conduction at this voltage is expected CV behavior rather than a defect.
- **Standing Revised Charging Acceptance Criteria (1–10)**: Criteria 1–9 met via faithful GPL-2.0 vendor port (`mt6357-vendor-linear.h`); Criterion 10 (supervised hardware regression on existing DROK rig) is the final gate before enabling unattended native charging.

## 14. MT6357 PMIC Data Sheet V1.0 (2017-08-09) Reconciliation (2026-12-14)

Direct verification against `MT6357_PMIC_Data_Sheet_V1.0.pdf` (253 pages) vs. Kernel #106:

- **Electrical tolerances (p. 32)**: CV and `VBAT_OV` threshold accuracy = `±30 mV` (our conservative `4.10 V` CV / `4.20 V` `VBAT_OV` profile leaves `> 170 mV` margin below the `4.40 V` stock CV).
- **Autonomous hardware protections (pp. 47, 49, 50, 119)**:
  - **Input UVLO/OVP (p. 47)**: Charger autonomously disabled when `VCDT < 4.3 V` or `> VCDT_HV_VTH` (`6.0 V` in Kernel #106).
  - **Battery OVP (pp. 49, 119)**: `RG_VBAT_OV_EN` (`CHR_CON0` bit 5) provides autonomous hardware battery over-voltage driving protection.
  - **Dead-battery timers (p. 50)**: Autonomous `5 min` (`T1`, `VBAT < 2.7 V`) and `35 min` (`T2`) timers disable the charger.
- **Current sense scaling (`CS_VTH`, p. 119)**: `CHR_CON0[3:0]` (`RG_CS_VTH`) is tabulated at `Rcs = 65 mΩ`. On Vortex V3 (`Rcs = 56 mΩ`), nominal `70 mA` (`selector 15`) corresponds to `~81 mA` (`~0.08C` on the `1000 mAh` cell).
- **Charger Watchdog (`CHR_CON9`, `0x0B9A`, pp. 123–124)**:
  - `RG_CHRWDT_WR` (bit 7): resets WDT and latches `CHRWDT_TD` into `PCHR_DIG`.
  - `RG_CHRWDT_EN` (bit 6): active when `CHR_EN == 1`.
  - `RG_CHRWDT_TD` (bits 5:2): `0=4 s`, `1=8 s`, `2=16 s`, `3=32 s` (matches Kernel #106 `selector 3`).
  - **Remaining unverified detail**: `CHR_CON9` does not verbatim state whether `CHRWDT` expiry opens the pass-FET directly in silicon without AP intervention (strongly implied by `CHRWDT_REG_RSTB_STATUS` and vendor `watchdog_int_handler`), which can be directly observed on the DROK ammeter during supervised Criterion 10 regression.

## 15. First Supervised Native Linux 6.18.67 Physical Charging Regression Passed (Kernel #108, 2026-12-14)

Archived in `artifacts/vortex-v3/charging-mode/flash108-supervised-regression.log` (`70 mA` / `4.10 V` CV, bounded `20 s` authorization with immediate `echo 0` cancellation at `t ≈ 10 s`):

| Phase | `CHR_EN` | `CHRWDT_EN` | `ISENSE − BATADC` | Offset-Corr (`56 mΩ`) | `FG_CIC2` | `VBAT` | `Temp` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `BEFORE` | `0` | `0` | `−0.463 mV` | `~0 mA` | `−83.9 mA` | `4.056 V` | `27.2 °C` |
| `DURING_2S` | `1` | `1` | `+2.400 mV` | `+52.7 mA` | `−17.9 mA` (`Δ +66.0 mA`) | `4.085 V` | `27.0 °C` |
| `DURING_7S` | `1` | `1` | `+3.172 mV` | `+66.4 mA` | `−41.5 mA` | `4.086 V` | `27.1 °C` |
| `AFTER_CANCEL` | `0` | `0` | `−0.731 mV` | `~0 mA` | `−78.9 mA` | `4.060 V` | `27.2 °C` |

- **Verified**: Native `CHR_EN=1` + `CHRWDT_EN=1` activation, `~66 mA` physical pass-FET conduction confirmed simultaneously by `ISENSE − BATADC` and `FG_CIC2`, `VBAT` regulated below `4.100 V` CV, and immediate clean software shutdown (`CHR_EN=0`, `CHRWDT_EN=0`, `hw_shutdown_fault=0`).
- **Remaining limitations**: Unattended charging remains disabled (`CHR_EN=0` default); higher current limits (`450 mA`) and autonomous `CHRWDT` expiry pass-FET cutoff without AP intervention remain unverified.

## 16. Finite Remaining Phase B Plan to Vendor-Equivalent Unattended Charging (`vortex-v3-charging-k108`)

- **Verified on Kernel #108 (`vortex-v3-charging-k108`, archived in `artifacts/vortex-v3/milestones/charging-functional-k108/`)**:
  - Physical charger conduction (`~66 mA` via `ISENSE − BATADC` and `FG_CIC2`, `~0.04 A` observed on DROK).
  - Vendor-derived policy integration (`mt6357-vendor-linear.h`), `CHR_EN=1` + `CHRWDT_EN=1` enablement, software-commanded physical shutdown (`echo 0`), charger current telemetry, and net battery current response.
- **Explicitly Outstanding**:
  - Positive net battery charging (`Ibat > 0`), sustained CV regulation, normal vendor charging current (`450 mA` / `4.40 V` CV with JEITA), autonomous `CHRWDT` electrical cutoff, and unattended charging.
- **Finite 3-Step Validation Plan (Each Step Requires Explicit Operator Authorization)**:
  1. **Step 1 — Supervised `200 mA / 4.20 V` Positive-Net Trial (30 s)**: Verify `Ibat > 0` (`FG_CIC2` positive), `ISENSE − BATADC ≈ +200 mA`, `DROK ≈ 0.20 A`, `9 s / 1 s` unloaded-VBAT pulse, and clean auto-expiry shutdown.
  2. **Step 2 — Supervised `450 mA / 4.40 V` Vendor-Equivalent Trial (60 s)**: Verify `DROK ≈ 0.45 A`, `ISENSE − BATADC ≈ +450 mA`, `FG_CIC2 ≈ +250–320 mA`, stable thermal/VBUS behavior, and clean cancellation/expiry.
  3. **Step 3 — Enable Default Native Charging**: Only after Steps 1–2 pass, enable default vendor-equivalent `LinearCharging` on USB plug-in (preserving all JEITA, VBUS, VBAT OV, WDT, and `hw_shutdown_fault` protections).

## 17. Step 1 (`200 mA / 4.20 V`) and Step 2 (`450 mA / 4.40 V`) Supervised Regressions Passed (Kernels #109–#110, 2026-12-14)

- **Step 1 — Kernel #109 (`c1423360`, `artifacts/vortex-v3/charging-mode/flash109-step1-200ma.log`)**:
  - Verified `~200 mA` physical charger current (`ISENSE − BATADC = +195.5 to +205.3 mA`), `+137.0 to +139.6 mA` positive net battery charging (`FG_CIC2`), independent DROK corroboration (`5.08 ± 0.01 V @ 0.20 A`), stable battery temperature, automatic `25 s` authorization expiry, effective physical shutdown (`CHR_EN=0`, `CHRWDT_EN=0`, `hw_shutdown_fault=0`).
- **Step 2 — Kernel #110 (`91725acf`, `artifacts/vortex-v3/charging-mode/flash110-step2-450ma.log`, `450 mA / 4.40 V` vendor-equivalent, `30 s` bounded authorization)**:

| Phase | `CHR_EN` | `CHRWDT_EN` | `state` | `ISENSE − BATADC` | Eq (`56 mΩ`) | `FG_CIC2` | `VBAT` | `VBUS` | `Temp` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `BEFORE` | `0` | `0` | `0 (IDLE)` | `−0.154 mV` | `−2.8 mA` | `−81.1 mA` | `4.041 V` | `5.106 V` | `27.0 °C` |
| `DURING_3S` | `1` | `1` | `1 (CC)` | `+25.234 mV` | `+450.6 mA` | `+407.4 mA` | `4.225 V` | `4.890 V` | `26.6 °C` |
| `DURING_15S` | `1` | `1` | `1 (CC)` | `+24.997 mV` | `+446.4 mA` | `+408.3 mA` | `4.238 V` | `4.919 V` | `26.8 °C` |
| `DURING_25S` | `1` | `1` | `1 (CC)` | `+26.233 mV` | `+468.5 mA` | `+408.6 mA` | `4.246 V` | `4.910 V` | `26.9 °C` |
| `AFTER_AUTO_EXPIRY` | `0` | `0` | `0 (IDLE)` | `−1.009 mV` | `−18.0 mA` | `−80.5 mA` | `4.071 V` | `5.073 V` | `27.4 °C` |

- **Independent DROK corroboration**: Operator observed **`5.09 V / 0.45 A`** during active Step 2 conduction, matching the stock `4.14.186` charging current (`0.45 A`) and `ISENSE − BATADC` (`+446.4 to +468.5 mA`).
- **Clean shutdown**: Automatic `30 s` authorization expiry returned to `CHR_EN=0`, `CHRWDT_EN=0`, `state=0 (IDLE)`, `hw_shutdown_fault=0`, `FG_CIC2 = −80.5 mA`.
- **Remaining Phase B acceptance requirements before unattended charging**:
  - Sustained CV regulation (`4.40 V` taper), charging termination (`CHR_TOPOFF` → `CHR_BATFULL`), and recharge hysteresis on hardware.
  - Autonomous fault-containment assessment (`CHRWDT` hardware cutoff without AP intervention remains explicitly unverified).
  - Unloaded-VBAT pulse sampling confirmation (Step 2 samples at `3 s / 15 s / 25 s` all landed inside active CC intervals).
  - Default physical charging remains disabled (`CHR_EN=0`) pending explicit authorization for sustained CV/termination validation.

## 18. Milestone `vortex-v3-charging-k110` and Finite Remaining Phase B Plan (2026-12-14)

- **Archived milestone**: `artifacts/vortex-v3/milestones/charging-functional-k110/` (tag `vortex-v3-charging-k110`, source revision `c34fcfd1`, Kernel #110):
  - Image: `vortex-v3-6.18.67-k110-charging-450ma.img` (SHA-256 `839a6b0dad877b9c9adbf3b95ccdc5bbae969bfac1118ce011b3f978e11c0f94`)
  - Kernel patch: `0001-vortex-v3-bringup.patch` (SHA-256 `b8cbc9b7b9814de574ab53f25c854593e57b4a2038a5fcfb60d8572c39f79253`)
  - Import tree: `kernel-import-tree.txt` (SHA-256 `b6f94de7ce43df9ef1df6c4ddd432d8fa0e0afe3eaa78958541f0fe009702a07`)
  - Regression log: `flash110-step2-450ma.log` (SHA-256 `d39322d68f0437cd63ad577c0dd5e444461b5d82581ed49911bc008e2a167cc1`)
  - Rollback images preserved: `charging-functional-k108`, Kernel #109 (`vortex-v3-charge-step1-200ma-v1.img`), `audio-functional-k102`.
- **Recorded Step 2 metrics**:
  - Average sampled charger current (`ISENSE − BATADC` / `56 mΩ`): **`455.2 mA`** (`450.6`, `446.4`, `468.5 mA`).
  - Average sampled net battery current (`FG_CIC2`): **`+408.1 mA`** (`+407.4`, `+408.3`, `+408.6 mA`).
  - External DROK observation: **`5.09 V / 0.45 A`**.
  - Automatic `30 s` authorization expiry, effective physical shutdown (`CHR_EN=0`, `CHRWDT_EN=0`, `state=0`), and **`hw_shutdown_fault=0`**.
- **Completed CC experiments (do not repeat without concrete evidence of a defect)**: `70 mA` (Kernel #108), `200 mA` (Kernel #109), and `450 mA` (Kernel #110).

### Finite Remaining Validation Plan (5 Focused Gates — No Unattended Charging Until Complete)

1. **Complete Unloaded-VBAT Pulse Observation**:
   - Capture synchronized `0.5 s` telemetry (`timestamp`, `CHR_EN`, `request_unloaded_pulse`, `ISENSE − BATADC`, `FG_CIC2`, `VBAT`) across a full `9 s` CC + `1 s` unloaded-VBAT cycle to distinguish true `CHR_EN=0` charging interruptions from sequential ADC sampling artifacts.
2. **Sustained CV Regulation (`4.40 V` taper)**:
   - Under explicit supervised authorization when `VBAT` approaches `4.40 V`, observe `VBAT` clamping within the MT6357 datasheet `±30 mV` CV tolerance and charger current tapering smoothly below `450 mA` while `VBUS` and battery temperature remain within JEITA normal bounds.
3. **Charge Termination (`CHR_TOPOFF` → `CHR_BATFULL`)**:
   - Verify policy transition from `CHR_CC` → `CHR_TOPOFF` → `CHR_BATFULL` and physical `CHR_EN=0` termination once the vendor top-off current/timer criteria are met.
4. **Recharge Hysteresis (`V_RECHARGE`)**:
   - Verify that after `CHR_BATFULL`, charging remains off (`CHR_EN=0`) above `V_RECHARGE` and re-enters `CHR_CC` only after `VBAT` drops below the vendor recharge threshold.
5. **Autonomous Fault Containment Classification**:
   - **Documented manufacturer protections** (accepted from `MT6357_PMIC_Data_Sheet_V1.0.pdf`, pp. 32, 47, 49, 50, 119): VCDT `<4.3 V` / HV cutoff, autonomous `RG_VBAT_OV_EN` battery OVP, `5 min / 35 min` dead-battery timers, hardware CC/CV regulation.
   - **Demonstrated software-commanded shutdown** (verified on Kernels #108–#110): immediate `echo 0` cancel, automatic authorization expiry, fail-closed `mt6357_chr_hw_disable_seq()` readback (`CHR_EN=0` before `CHRWDT_EN=0`), `hw_shutdown_fault` latch.
   - **Unverified autonomous hardware watchdog cutoff**: whether `CHRWDT` (`32 s`) expiry opens the pass-FET in silicon without AP intervention remains explicitly unverified and must not be represented as verified.
   - **Policy**: Default physical charging remains disabled (`CHR_EN=0`), authorization duration is not extended, and unattended charging is not enabled automatically.

## 19. Consolidated Final Phase B Lifecycle Validation Procedure (No Kernel Rebuild Required)

Uses existing **Kernel #110** (`vortex-v3-charging-k110`: `battery_cv_uv = 4.400 V`, `topoff_uv = 4.350 V`, `recharge_uv = 4.150 V`, `term_current_ua = 50 mA`, `9 s` CC + `1 s` unloaded-VBAT pulse) and the read-only `0.5 s` monitor [`scripts/vortex-charge-lifecycle-monitor.py`](../../../scripts/vortex-charge-lifecycle-monitor.py).

### Consolidated Sessions (2 Minimal Supervised Sessions)

1. **Session A — Unloaded-VBAT Pulse Observation (`30 s`, Kernel #110 as-is, no reflash)**:
   - **Preconditions**: DROK at `5.10 V`, `500 mA` current limit, physical VBUS disconnect within reach, operator present.
   - **Procedure**: Run `scripts/vortex-charge-lifecycle-monitor.py --duration 35 --interval 0.5 --out artifacts/vortex-v3/charging-mode/flash110-pulse-05s.csv` alongside a single `25 s` supervised authorization (`echo 25 > charge_supervised_auth_sec`).
   - **Pass criteria**: At least 2 complete `9 s` CC (`CHR_EN=1`, `I_chr ≈ +450 mA`) → `1 s` unloaded-VBAT pulse (`pulse=1`, `CHR_EN=0`, `I_chr ≈ 0 mA`, `VBAT` drops to unloaded OCV) → CC recovery cycles, followed by clean automatic `25 s` expiry (`CHR_EN=0`, `CHRWDT_EN=0`, `hw_shutdown_fault=0`).
2. **Session B — Sustained CV Taper, Termination (`CHR_TOPOFF` → `CHR_BATFULL`), and Recharge Hysteresis**:
   - **Preconditions**: Battery pre-replenished near `4.30–4.35 V` (e.g., via known-good stock charging or bounded supervised sessions), DROK `5.10 V / 500 mA`, operator present with physical VBUS disconnect.
   - **Pass criteria**:
     - `VBAT` clamps within MT6357 datasheet `4.400 V ± 30 mV` (`≤ 4.430 V`) while `I_chr` tapers smoothly below `450 mA`.
     - Unloaded `VBAT ≥ 4.350 V` transitions policy `CHR_CC` → `CHR_TOPOFF`; `I_chr ≤ 50 mA` transitions `CHR_TOPOFF` → `CHR_BATFULL` with physical `CHR_EN=0`.
     - While `VBAT > 4.150 V`, `CHR_EN` stays `0`; once `VBAT < 4.150 V`, policy re-enters `CHR_CC`.

### Mandatory Abort Conditions (Immediate `echo 0` Cancel + Physical VBUS Disconnect)
- `VBAT > 4.450 V` or `Temp ≥ 45.0 °C` or `Temp ≤ 0.0 °C`.
- `hw_shutdown_fault != 0` or `CHR_EN=1` persisting `> 2 s` after cancel/expiry.
- DROK current `> 0.52 A` or unexpected voltage collapse `< 4.50 V`.

### Evidence Boundary (Before Production Default-On Charging)
- **Accepted via manufacturer datasheet + vendor equivalence + host tests**: VCDT `<4.3 V`/HV cutoff, autonomous `RG_VBAT_OV_EN` battery OVP, dead-battery timers, JEITA band transitions, and `mt6357_chr_hw_disable_seq()` fail-closed readback.
- **Demonstrated on hardware (Kernels #108–#110)**: `70/200/450 mA` CC regulation, DROK agreement (`0.45 A`), `echo 0` cancel, automatic expiry shutdown, and **Session A (`0.5 s` unloaded-VBAT pulse)**.
- **Unverified**: Autonomous `CHRWDT` pass-FET cutoff without AP intervention remains explicitly documented as unverified; independent physical VBUS disconnect is required during supervised sessions.

## 20. Session A Unloaded-VBAT Pulse PASS & Vendor Policy Reconciliation (Kernel #110, 2026-12-15)

### Session A Results (`artifacts/vortex-v3/charging-mode/flash110-sessionA-pulse.csv`, `25 s` auth, `0.5 s` cadence)

| Interval | `CHR_EN` | `CHRWDT_EN` | `state` | `pulse` | `FG_CIC2` (`I_net`) | `VBAT` | `Temp` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `0.00–1.00 s` (`BEFORE`) | `0` | `0` | `0 (IDLE)` | `0` | `−178 mA` | `3.967 V` | `26.6 °C` |
| `1.50–10.50 s` (CC Cycle 1) | `1` | `1` | `1 (CC)` | `0` | `+303 to +344 mA` | `4.111 → 4.160 V` | `25.8–26.3 °C` |
| **`11.00–11.50 s` (Pulse 1)** | **`0`** | **`0`** | **`1 (CC)`** | **`1`** | **`−258 → −191 mA`** | **`3.959 → 3.984 V`** | `26.8–27.0 °C` |
| `12.00–19.50 s` (CC Cycle 2) | `1` | `1` | `1 (CC)` | `0` | `+296 to +322 mA` | `4.156 → 4.166 V` | `25.9–26.2 °C` |
| **`20.00–20.50 s` (Pulse 2)** | **`0`** | **`0`** | **`1 (CC)`** | **`1`** | **`−177 → −187 mA`** | **`4.010 → 3.993 V`** | `26.8 °C` |
| `21.00–26.00 s` (CC Cycle 3) | `1` | `1` | `1 (CC)` | `0` | `+297 to +323 mA` | `4.145 → 4.170 V` | `26.0–26.3 °C` |
| `26.50–32.00 s` (`EXPIRY`) | `0` | `0` | `0 (IDLE)` | `0` | `−176 to −199 mA` | `3.995 → 3.991 V` | `26.8–27.0 °C` |

- **PASS**: Two complete `9 s` CC → `1 s` physical `CHR_EN=0` unloaded-VBAT pulse → CC recovery cycles captured cleanly at `0.5 s` cadence, corroborated externally on the DROK at **`5.08–5.09 V / 0.45 A`**, followed by clean automatic `25 s` expiry (`CHR_EN=0`, `CHRWDT_EN=0`, `hw_shutdown_fault=0`). *(Note: `I_chr` raw ADC scale in the monitor CSV needs `ch0`/`ch1` channel-gain alignment; `CHR_EN`, `pulse`, `FG_CIC2`, `VBAT`, and `Temp` are exact.)*

### Pre-Session B Vendor vs. Native Policy Reconciliation

| Parameter | Stock Vendor `4.14.186` | Native Kernel #110 | Status / Intentional Difference |
|---|---|---|---|
| `battery_cv_uv` (Normal JEITA) | `4.400 V` | `4.400 V` | **Matched** |
| `topoff_uv` (CC → TOPOFF) | `4.350 V` | `4.350 V` | **Matched** |
| `recharge_uv` (BATFULL → CC) | `4.150 V` | `4.150 V` | **Matched** |
| `term_current_ua` (TOPOFF → FULL) | `120 mA` | `50 mA` | **Intentional difference**: native `50 mA` is tighter (longer top-off taper); align to vendor `120 mA` before Session B / production default-on so termination matches stock behavior. |
| JEITA bands & CV | Stock `vendor-live.dts` | Ported in `mt6357-vendor-linear.h` | **Matched** (host equivalence tested) |
| Safety timeout & WDT | `12 h` total / `3 h` topoff / `32 s` WDT | `12 h` total / `3 h` topoff / `32 s` WDT | **Matched** (`CHRWDT` autonomous silicon cutoff remains unverified) |

## 21. Session B Sustained `4.400 V` CV Regulation & Current Taper (Kernel #113, 2026-12-15)

Archived in `artifacts/vortex-v3/charging-mode/flash113-sessionB-lifecycle.csv` (`600 s` bounded supervised authorization, `2.0 s` cadence, DROK physical cutoff button present):

| Time | `CHR_EN` | `WDT` | `state` | `pulse` | `FG_CIC2` (`I_net`) | `VBAT` | `Temp` | Notes |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `0 s` | `0` | `0` | `0 (IDLE)` | `0` | `−149.0 mA` | `4.199 V` | `19.6 °C` | Relaxed OCV baseline |
| `2 s` | `1` | `1` | `1 (CC)` | `0` | `+365.9 mA` | `4.360 V` | `19.3 °C` | Active CC ramp |
| `4 s` | `1` | `1` | `2 (TOPOFF)` | `0` | `+267.5 mA` | `4.401 V` | `19.3 °C` | Entered `CHR_TOPOFF` + `4.400 V` CV clamp |
| `60 s` | `1` | `1` | `2 (TOPOFF)` | `0` | `+190.2 mA` | `4.399 V` | `19.5 °C` | Smooth CV current taper |
| `100 s` | `1` | `1` | `2 (TOPOFF)` | `0` | `+158.7 mA` | `4.399 V` | `19.6 °C` | Continued taper |
| `500 s` | `1` | `1` | `2 (TOPOFF)` | `0` | `+117.6 mA` | `4.396 V` | `19.6 °C` | Charger-path `I_chr ≈ 280 mA > 120 mA` (no premature termination) |
| `600 s` | `1` | `1` | `2 (TOPOFF)` | `0` | `+109.4 mA` | `4.397 V` | `19.8 °C` | Held `4.400 V ± 6 mV` for full 10 min |
| `602–610 s` | `0` | `0` | `0 (IDLE)` | `0` | `−160.3 mA` | `4.288 → 4.267 V` | `19.8 °C` | Clean `600 s` expiry (`hw_shutdown_fault=0`); `+89 mV` OCV gain |

- **Verified**:
  - **Sustained hardware CV regulation**: `4.395–4.406 V` (`4.400 V ± 6 mV`, well inside MT6357 `±30 mV` spec) over `10` continuous minutes with `+0.5 °C` temperature rise (`19.3 → 19.8 °C`).
  - **Smooth current taper & high-load non-termination**: `I_net` tapered monotonically from `+365.9 mA` → `+109.4 mA`, corroborated externally on the DROK (`5.07–5.09 V`, `0.37 A` tapering to `0.20–0.27 A`, with brief `0.00 A` drops every `10 s` matching the `1 s` unloaded-VBAT pulse), with `ISENSE−BATADC` charger-path termination correctly avoiding premature cutoff under `~165 mA` system load.
  - **Unloaded-VBAT pulses**: Cleanly repeated throughout `CHR_TOPOFF` (`4.247 → 4.282 V` OCV progression).
  - **Clean automatic `600 s` expiry**: `CHR_EN=0`, `CHRWDT_EN=0`, `hw_shutdown_fault=0`.
- **Not yet reached within `600 s` window**: `CHR_TOPOFF` → `CHR_BATFULL` (`I_chr ≤ 120 mA` × 6 samples) and `4.150 V` recharge hysteresis (cell OCV reached `4.288 V`, still tapering down from `~275 mA` charger-path current; this is normal Li-ion CV tail physics, not a driver defect).

## 22. Kernel #117 Consolidated Lifecycle Candidate & Final Acceptance Report (2026-12-15)

- **Archived candidate**: `artifacts/vortex-v3/charging-mode/vortex-v3-charge-k117-lifecycle.img` (SHA-256 `b7f4a4f4f1a08c5d38b7e6457ba69825ea43ceeda4cd6a6fce508f558b047e80`, commit `f76a074c`, disabled-mode baseline archived in `flash117-baseline.log`).
- **Rollbacks preserved**: Kernels #108, #109, #110 (`vortex-v3-charging-k110`), #111, #112, #113 (`vortex-v3-charging-cv-k113`), #114, #115, #116.
- **Consolidated vendor-aligned policy & instrumentation**:
  - `ISENSE − BATADC` (`56 mΩ`, 15-bit `128`-sample PMIC hardware averaging) charger-path termination at `120 mA`.
  - Strict 6-consecutive-sample `10 s` debounce (`ichg_valid == 0` and `ichg_ua < 0` reset `full_check_count` with explicit `last_term_reset_reason`).
  - Unloaded-VBAT `1 s` pulse restricted exclusively to `CHR_CC` (matching vendor `mtk_linear_chr_topoff()`), with explicit CC-to-TOPOFF carryover guard.
  - `batfull_latched` separated from temporary authorization / USB source loss / sensor faults; cleared only on physical USB disconnect or valid `VBAT ≤ 4.150 V` recharge hysteresis.
  - `batfull_reason` (`0=none`, `1=normal_current`, `2=topoff_timeout`) and `batfull_latched` exported in `vendor_linear_shadow`, plus zero-ADB-overhead `vl_term` `dmesg` trace.

### Final Lifecycle Acceptance Matrix

| Acceptance Gate | Status | Evidence / Remaining Requirement |
|---|---|---|
| CC regulation (`70 / 200 / 450 mA`) & DROK agreement | **ACCEPTED** | Kernels #108–#110 (`vortex-v3-charging-k110`), `5.09 V / 0.45 A` |
| `9 s / 1 s` unloaded-VBAT pulse (`CHR_CC`) | **ACCEPTED** | Session A (`flash110-sessionA-pulse.csv`, `0.5 s` cadence) |
| Sustained `4.400 V` CV regulation & current taper | **ACCEPTED** | Session B (`vortex-v3-charging-cv-k113`, `4.395–4.406 V` over 10 min) |
| Standalone graphical recovery UI & battery telemetry | **ACCEPTED** | Kernel #111 physical `Volume Up` recovery verification |
| Natural `TOPOFF` → `BATFULL` (`6 × 10 s` `≤ 120 mA`) | **PENDING** | Quiet (zero-ADB-polling) run on Kernel #117 verified via `vl_term` `dmesg` (`batfull_reason=1`, `CHR_EN=0` before expiry) |
| `BATFULL` persistence & `4.150 V` recharge hysteresis | **HOST-VERIFIED** | Host-tested in `test-vendor-linear.c` (`dba107df`/`f76a074c`); on-hardware confirmation paired with `BATFULL` run |
| Autonomous fault containment (`CHRWDT` silicon cutoff) | **INCONCLUSIVE (CLOSED)** | Documented PMIC silicon OVP (`RG_VBAT_OV_EN=1`), HW CV (`HWCV_EN=1`), and VCDT UVLO/OVP accepted; `mtk-wdt` is `state=inactive` and does not guarantee charger shutdown across boot failures; autonomous `CHRWDT` pass-FET cutoff remains unverified |
| Default-enabled unattended native charging | **FROZEN (DISABLED)** | Kernel #117 frozen at `CHR_EN=0` default; natural `BATFULL` termination & recharge hysteresis preserved as outstanding requirements |

## 23. Battery Percentage Falls Under Load: Fixed in Kernel #147, Verified on the Phone (2026-12-15)

- **Symptom**: `capacity` fell from 41% to 30% in about 4 minutes of Wi-Fi traffic and returned to 40% at rest.
- **Measured** (`artifacts/vortex-v3/charging-mode/soc-load-trace-20261215.log`, 208 samples of `soc_diag`, about 1 Hz,
  idle, Wi-Fi download, idle): the coulomb counter fell 9.1 mAh (0.9% of 996.4 mAh) while the filtered SOC fell from
  38.7% to a sampled low of 30.3%, then settled near 33.7%.
- **Cause, in `vortex_v3_soc_update_ex()`** (`vortex-v3-battery-soc.h`):
  1. The worker calls it every second and each call blends in 10% of the voltage estimate, so the result follows
     voltage with a time constant of about 10 s.
  2. The per-call counter change is converted to whole 0.1% steps (996 uAh). One second at 200 mA is about 56 uAh, so it
     always truncates to 0, and `last_car_uah` still advances: the measured charge is discarded.
  3. Load compensation exists, but the profile resistance (about 0.16 Ohm) leaves part of the sag uncorrected, and near
     3.76 V a few mV are worth about 1%.
- **Fix** (`vortex_v3_soc_update()`): SOC is kept in uAh, so no counter change is lost. The voltage correction uses
  elapsed time: time constant 30 min at light load (below 160 mA), 2 h under load, 60 s when the voltage reads below
  5%, and 20 s during the first 2 min of light load after boot, to find the start value. A failed sample is skipped and
  the next one covers the gap.
- **Host evidence**: `test-battery-soc.c` (11 groups, address and undefined-behaviour sanitizers) passes. Replaying the
  phone trace: 0.9% used, old kernel fell 8.4 points, new code falls 1.2. The replay treats the start value as settled,
  because the phone had been up 40 min; if it boots straight into a heavy load, the start value can be about 4 points
  low and then recovers over tens of minutes.
- **Phone evidence (#147, flashed to `boot_a` with the owner's approval)**: four busy CPU loops for 160 s (-275 mA,
  VBAT 3.807 to 3.723 V), then rest: 1.5% used, the reading fell 1.9 points. The old blend applied to the same samples
  would have fallen about 17. Logs: `gauge147-{idle,cpuload}.log`.
- **After boot** the reading starts low, because it starts from the sagging boot voltage: 30% at first, 45.6% after about
  80 s at light load. `vortex-flash-boot.sh` can therefore refuse a flash in the first minute after boot.
- **Not verified on the phone**: Wi-Fi traffic on #147 (the rebuilt modules load, start, pass WPA2 and unload; DHCP
  offered an address that another device already used, the phone refused it, and the test gave up before a new one
  came. An earlier version of this line wrongly said the network was out of range), suspend, near-empty behaviour.
- **Image**: Kernel #147, `artifacts/vortex-v3/charging-mode/vortex-v3-k147-battery-gauge.img`, SHA-256
  `b6a438c89a7be99815cc8939500aa1c4fbef9eec2936775fd8a381a57724e3b3`. Rollback: #146.

## 24. Supervised Charging Trial Ended by a Loss of Battery Power, Contact Replaced (Kernel #146, 2026-12-15)

- `scripts/vortex-supervised-charge.py` grants 60 s of authorization at a time, renews it every 10 s only after fresh
  checks (faults, watchdog, limits, voltage, temperature, USB, same boot), stops at a coulomb-counter target, a time
  limit or any failed check, and confirms on the registers that the charger is off.
- **Trial**: 450 mA setting, `FG_CIC2` about +396 mA, VBAT 4.06 V, 22 C. After about 30 s the phone disappeared and
  rebooted. The RTC and the ramoops memory were lost, and the journal shows no shutdown or kernel fault. That points to
  a total power loss, not a crash.
- **Owner's finding**: the earlier repair of a battery contact is coming loose. The owner is making a replacement contact.
- **After the owner fitted the replacement contact**:
  - Charger off: no dropouts; sag 31.7-38.0 mV for 94 mA, as in section 10 (31.7 mV).
  - 4-minute trial: `FG_CIC2` +377 to +390 mA, 22.9 mAh added, 25.9 C maximum, charger confirmed off.
  - The voltage step at charger start fell from about 0.58 Ohm to 0.38 Ohm, so the old contact had added about 0.2 Ohm.
  - Owner's supply reading: 5.08 V, 0.45 A.
- **Mistake**: before the #147 flash the stop command did not reach the supervisor, and the phone was rebooted to
  fastboot with charging still authorized. The kernel came back with the charger off and no fault. Why the `pkill`
  pattern missed is not known. Stopping by process ID was then tested and works; confirm `charger_enabled=0` before any
  reboot.
- The check for a reboot was added after the trial: without it the script could have resumed charging on a phone that
  had just lost power. Tested on the phone: stop by signal, time limit, phone
  rebooted, over-current. Every other condition was tested on the host with injected values only.
- **False over-current stop (21:27, #147)**: one `ichg_ua` sample above 560 mA ended the charge and the charger was
  confirmed off. `FG_CIC2` was a steady 406 mA and the supply is limited to 0.5 A, so the sample was almost certainly
  wrong; its value was not logged. `ichg_ua` subtracts two sequential ADC readings and ranged from 321 to 535 mA at constant
  current. Above 560 mA it now needs three samples a second apart; above 800 mA, or `FG_CIC2` above 520 mA, it stops
  at once. The sample that trips a check is now logged.
- Main LCD blanked with `setterm --blank force` on tty1 (panel asleep, DPMS off): about 20 mA more reaches the battery.
