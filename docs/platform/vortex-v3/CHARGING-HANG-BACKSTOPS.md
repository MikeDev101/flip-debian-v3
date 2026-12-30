# Vortex V3: charging hang backstops (add-on patches)

> Since Kernel #151 charging is automatic and the 32 s watchdog is fed by the kernel safety loop. Current behaviour and
> test results: AUTOMATIC-CHARGING.md. This page describes the two earlier patches and their bench procedure.

Status, 2026-12-15: **bench A passed on the phone with Kernel #148 (three runs). Bench B: the phone recovers from an unfed
watchdog with the charger off, but a PMIC reset is not proven.** Results below, with each bench.

**Read on the phone, first boot of #148:** `TOP_RST_MISC = 0x1225`, so `wdtrstb_en=1` and `wdtrstb_deb=1` before anything
wrote them. `WDT_MODE = 0x5d`: the SoC watchdog is running and `WDT_MODE_EXRST_EN` is already on. The boot chain sets all
of this, and the kernel feeds the watchdog from then on (`WATCHDOG_HANDLE_BOOT_ENABLED`; the phone stays up with
nothing holding `/dev/watchdog`). So the claims below that a hung kernel never resets the PMIC, and that the watchdog
must first be started from the rootfs, are wrong for this phone, and patch 2 adds nothing to its normal settings.

These two patches close the two gaps that keep unattended charging frozen at
Kernel #117 (CHARGING-VALIDATION-PLAN.md section 22, "Autonomous fault
containment: INCONCLUSIVE"). They sit in `kernel-patches/vortex-v3/charging/`
and are part of every kernel build since December 16 (owner); they do nothing until root writes their attributes. They apply in order on top of
`0001-vortex-v3-bringup.patch` at kernel tree
`747cafc790862048d803ad134f0aa39e98f5bbd8` (commit `0594eaf4`).

| Patch | Gap it closes | Changes to default behaviour |
|---|---|---|
| `0001-mt6357-battery-chrwdt-cutoff-test.patch` | Nobody has shown that CHRWDT expiry stops live charging | None. Adds the `chrwdt_cutoff_test` attribute, which does nothing until written |
| `0002-mt6357-pmic-reset-on-watchdog-bite.patch` | A hung kernel never resets the PMIC: `RG_WDTRSTB_EN` resets to 0, and mtk_wdt never sets `WDT_MODE_EXRST_EN` itself | None. `mtk_wdt.vortex_exrst` defaults to 0 and `pmic_wdtrstb` is runtime-only |

Host evidence: Linux 6.18.67 with `0001-vortex-v3-bringup.patch` reconstructs
tree `747cafc7…` exactly. Both patches apply in order on it, and
`mt6357-battery.o` and `mtk_wdt.o` build for arm64 with `W=1` with no
warnings. checkpatch `--strict` reports nothing beyond the missing
Signed-off-by.

## How to build the test kernel

The normal build has them: `prepare-kernel.sh`, then `build-kernel.sh` ([BUILD.md](BUILD.md)). A source tree made before
December 16 without them is refused: use another `VORTEX_ARTIFACTS` directory. Loadable modules (Wi-Fi, keypad light) must be rebuilt against this kernel. Flashing needs the owner's go-ahead,
as always. To make them permanent, re-export them into
`0001-vortex-v3-bringup.patch` and update `kernel-import-tree.txt`, with the
owner of that patch.

## Patch 1: what the cutoff test does

`echo 1 > /sys/class/power_supply/battery/device/chrwdt_cutoff_test`

- **Refuses to start** (`EPERM`, `EAGAIN` or `EBUSY`) unless all of these hold:
  supervised authorization is active with at least 10 s left; the policy is in
  CC or TOPOFF and not in its 1 s unloaded pulse; `CHR_EN=1`, `CHRWDT_EN=1` and
  the expiry flag is clear; charger-path current is at least 250 mA, so a real cut moves the battery current by more than 200 mA (run it at the 450 mA setting); VBAT is at
  most 4.43 V; the battery is between 0 and 45 °C; and `watchdog_test` is off.
- **Programs a 4 s window** (`TD=0` with `WR`) and stops kicking. For the
  window, nothing in software can clear `CHR_EN`. The policy worker pauses,
  `apply_hw_state()` neither kicks nor re-arms, and the watchdog IRQ stops
  disabling. Its own 100 ms loop watches `CHRWDT_OUT`, `CHR_EN`, the
  charger-path current (`ISENSE − BATADC` over 56 mΩ), the fuel-gauge
  battery current, VBAT and temperature.
  It also counts calls to `mt6357_charger_disable()`, so a software disable
  can never pass for a hardware one.
- **Always ends** with charging disabled through the fail-closed sequence and
  the supervised authorization revoked. `VBAT_OV`, `VCDT_HV` and the CV loop
  stay armed throughout. Worst case: about 9 s at the already-authorized
  450 mA (expiry at the 7 s limit plus the 2 s confirmation window).

| `result` | Meaning |
|---|---|
| `pass` | Charger-path current at least 250 mA at the last reading before expiry, expiry flag after at least 3 s, then 3 consecutive readings with charger-path current at or below 60 mA **and** battery current at least 200 mA below its pre-expiry value, with no software disable. `reason` says whether `CHR_EN` still read 1 |
| `fail_no_expiry` | No expiry flag by 7 s |
| `fail_current_after_expiry` | No confirmed cut 2 s after expiry. **The hardware does not cut the charge** |
| `inconclusive` | Current low on 2 consecutive readings, or at the last reading, before expiry (for example a loose contact); expiry before 3 s; or `CHR_EN` cleared before any expiry |
| `aborted` | VBAT, temperature, read error, lost authorization, or any software disable |

**Why two sensors.** `ISENSE − BATADC` is two separate ADC conversions of
rails that move with system load, because VBAT is also the system rail on
this phone. In supervised charging on 2026-12-15 it swung from 321 to
535 mA at a 450 mA setting, while the fuel-gauge battery current held near
406 mA. Its resolution is also coarse, about 18 mA per mV. One reading
therefore proves nothing, so the cut needs 3 consecutive readings that
agree with the gauge. The same noise applies to any software stop threshold
on charger-path current: debounce it or average it, and do not trip on a
single sample. The DROK meter is the independent check.

## Patch 2: what the reset chain does

- `mtk_wdt.vortex_exrst=1` (kernel command line, or at runtime through
  `/sys/module/mtk_wdt/parameters/vortex_exrst`, Vortex compatible only)
  makes `mtk_wdt_start()` also set `WDT_MODE_EXRST_EN`, so a watchdog bite
  pulses WDTRSTB. On its own this is harmless, because the PMIC ignores the
  pin while `RG_WDTRSTB_EN=0`.
- `pmic_wdtrstb` (attribute). Reading shows `TOP_RST_MISC` (`0x014c`).
  Writing `1` sets `RG_WDTRSTB_EN` plus its 1.6 ms debounce, with readback.
  Writing `0` restores the reset default. It is runtime-only, so a wrong
  assumption costs one reboot, never a boot loop.
- Per MT6357 datasheet 3.2.13.2, WDTRSTB then resets every PMIC module.
  `CHR_CON1` resets to `0x0104`, which means `CHR_EN=0`.
- For a hung kernel to bite, the SoC watchdog must be running (for example
  systemd `RuntimeWatchdogSec`). That is **not** part of this patch, and it
  would be a tracked rootfs step of its own.
- **Known side effect to check:** the Vortex restart handler already sets
  `EXRST_EN`. With `pmic_wdtrstb=1`, every reboot may therefore also reset
  the PMIC.

## Bench procedure

Prerequisites for every step: the owner has confirmed the battery contact is
repaired; the DROK supply is at 5.10 V with a 0.50 A limit; and the owner is
present with the physical VBUS disconnect in reach. Abort conditions are as
in CHARGING-VALIDATION-PLAN.md section 19.

### A. Charger watchdog cuts live charging (patch 1)

1. Battery at 3.8 to 4.2 V and 15 to 35 °C. Connect the DROK.
2. `echo 30 > …/charge_supervised_auth_sec`. Wait until
   `vendor_linear_shadow` shows CC and the DROK reads about 0.45 A, then wait
   past the next 1 s pulse.
3. `echo 1 > …/chrwdt_cutoff_test`. Watch the DROK: it should fall to about
   0.00 A roughly 4 s later.
4. `cat …/chrwdt_cutoff_test` and save `dmesg | grep wdt_cut`.
5. Repeat twice more, with at least 60 s between runs.

**Pass:** three runs with `result=pass` and `out_ms` between 3000 and 6000,
each confirmed by the DROK. If any run shows `fail_current_after_expiry`,
disconnect VBUS. The charger watchdog cannot then be relied on, and that is
recorded as a finding.

**Result, 2026-12-15, Kernel #148** (`scripts/vortex-chrwdt-bench.sh`, supply 5.10 V / 0.50 A limit, owner present;
logs `artifacts/vortex-v3/charging-mode/chrwdt-cutoff-run{1,2,3}.log`):

| Run | Result | Expiry | Cut confirmed | Battery current before → lowest after |
|---|---|---|---|---|
| 1 | pass | 3.78 s | 4.00 s | +393 → −170 mA |
| 2 | pass | 3.78 s | 4.00 s | +398 → −126 mA |
| 3 | pass | 3.79 s | 4.00 s | +400 → −128 mA |

Every run: `hardware_cut_chr_en_cleared`, no software disable, highest battery voltage 4.32 V, 26.1 °C, charger off
and no fault afterwards. So the MT6357 clears `CHR_EN` by itself when nobody kicks its watchdog. Measured with the
4 s window; normal charging uses the same timer at 32 s, which was not timed under charge. The owner saw the supply go
from 0.45 A to 0.00 A in all three runs, and found run 1 longer; by the logs each whole run took about 18 s.

### B. A watchdog bite resets the PMIC (patch 2, no charging needed)

1. On a normal boot, record `cat …/pmic_wdtrstb`. This shows what the boot
   chain leaves.
2. **Reboot side effect.** `echo 1 > …/pmic_wdtrstb`, then reboot normally.
   Confirm the phone boots normally, the clock (RTC) is still right against
   the host, and `pmic_wdtrstb` reads `wdtrstb_en=0`.
3. **Control bite, no external reset.** Leave `vortex_exrst` at 0. Run
   `echo 1 > …/pmic_wdtrstb`, then make the watchdog bite. With nothing else
   holding `/dev/watchdog`, run
   `sudo sh -c 'exec 3>/dev/watchdog; sleep 600'`. After the reboot,
   `wdtrstb_en` should still read 1, unless the boot chain rewrites it (step 1
   tells you).
4. **Real bite.** `echo 1 > /sys/module/mtk_wdt/parameters/vortex_exrst` (it
   applies when `/dev/watchdog` is next opened) and repeat step 3. After
   the reboot, `wdtrstb_en` should read 0. The PMIC was reset, so `CHR_EN` was
   forced to 0.

**Pass:** step 2 boots cleanly and keeps the clock, and steps 3 and 4 differ
as predicted. Only then is it worth enabling the SoC watchdog in the rootfs
and making the two settings default.

**Result, 2026-12-15, Kernel #148** (`scripts/vortex-pmic-reset-bench.sh` with the module in
`build/targets/vortex-v3/modules/pmic-reset-probe/`; charger off; logs `charging-mode/pmic-reset-*.log`). It replaces
steps 2 to 4 above. Marker `0x5a5a` in the keypad light register `0x1e88` before each reset:

| Run | Reset line to the PMIC | Back in Debian | Marker after | Charger after |
|---|---|---|---|---|
| Normal reboot | on | 33 s | 0 | off, no fault |
| Control: watchdog left unfed | off | 81 s | 0 | off, no fault |
| Watchdog left unfed | on (normal setting) | 82 s | 0 | off, no fault |

- **Shown:** when nobody feeds the watchdog, the phone restarts by itself and comes up with the charger off.
- **Not shown:** that the PMIC is reset. The control also lost the marker, so either the PMIC is reset without that
  line or the boot chain clears the register. The test cannot tell these apart.
- The charger was off throughout, and the freeze was an unfed watchdog, not a real kernel hang.

## Not covered

- The cutoff test pauses the normal policy loop for up to 7 s. Its own loop
  checks VBAT and temperature, but not the VBUS window or JEITA bands.
- Patch 2 proves the PMIC resets on a bite. It does not set up the watchdog
  pinger, and it has not been checked against the stock boot chain's own use
  of `TOP_RST_MISC`.
- A partial hang, where the policy worker still runs but makes wrong
  decisions, is outside both backstops. That remains the job of the host
  tests for the policy code.
- Battery-terminal protection cannot be checked on this unit (section 6).
