# HS400 detour — #158 rejected; #156 retained (2026-12-17)

The owner asked to try HS400 after reviewing the historical benchmarks. Current
phone: Kernel #156, eMMC QE63MB, 8-bit DDR52, requested52MHz/actual47999984Hz,
1.8V signalling. Battery85%, automatic charging active, all mmc0 error counters0.
A non-destructive 16MiB direct read of boot_a measured76.6MB/s in this session.

The live EXT_CSD read reports revision8 and CARD_TYPE0x57: HS4001.8V is supported.
STROBE_SUPPORT=1 is recorded, but enhanced strobe is not enabled in this trial.
Negotiated host mode is recorded separately in mmc0/ios. EXT_CSD is read
through the MMC debugfs handler, which issues a fresh command, not a cache. Stock DT advertises8-bit/200MHz,
HS200 and HS4001.8V. No stock throughput baseline was found.

The existing #156 mtk-sd driver has prepare_hs400_tuning and
execute_hs400_tuning operations, including a DS delay sweep. Its hs400_tune
compatibility flag is MT8173-specific, not an overall HS400-support switch.
The #156 DT already configures the eMMC data-strobe pin. Whether MT6739's
register setup and tuning work at HS400 remains unverified on this port.

## Candidate and rollback

All local files are under artifacts/vortex-v3-hs400/ (ignored/private build
outputs). Baseline #156 image was copied from Claude's stabilization worktree
at3aeda025 and compared byte for byte with the live boot_a image prefix. A full
24MiB boot_a readback was also saved as boot_a-before.bin. The owner subsequently authorized the candidate flash and baseline promotion
only if stable. The candidate failed; restoration of #156 completed and was verified. Camera #157 and all original builds remain
untouched. Main port/vortex-v3 is still176b1413 plus earlier userspace edits.

- baseline-k156.img SHA256:
  `250595d73ffd76d79b38fe56cc78095b387924180bacd71ecc48746648d4dc6f`
- hs400-k158-recovery.img SHA256:
  `76fa42a151cc20b55724d377061c9ebcb54d942d5cf711de36103bb9065dbbae`

The isolated candidate copied #156's380MiB build output, changes only mmc0's
DT capabilities (add HS200/HS4001.8V, max200MHz) and adds vortex.recovery=1.
The copied head.o was rebuilt against that DT, then linked as #158. Existing
initramfs, MMC driver object and charger driver object match #156 byte for byte.
The candidate DT is verified to occur exactly once in the resulting Image.
The original external initramfs and boot packer were reused. Host build passed.

Recovery bypasses Debian root mounting and marks eMMC block devices read-only.
This avoids running the installed filesystem read-write on an unvalidated mode.
USB serial recovery shell and authenticated recovery SSH are the inspection
paths; Android userspace is not involved. The serial helper timed out against
normal Debian's login console; it expects the unprompted recovery shell, which
must be checked after the test boot. ADB may be absent in recovery.

## Planned acceptance and actual result

The latest owner handoff, CODEX-HANDOFF-20261218.md, states: "Mike approves every
flash." The owner explicitly approved the flash in chat; this also authorized
using it as the baseline only if stable. No source branch has been switched or merged.

1. Flash hs400-k158-recovery.img to boot_a only using vortex-flash-boot.sh.
   Its ADB wait may time out because recovery uses USB serial/SSH.
2. Confirm #158, recovery, no eMMC mounts, battery>30%, and mmc0/ios genuinely
   showing HS400,8-bit,1.8V; record the actual clock and tuning logs.
3. Run scripts/vortex-hs400-read-test.sh through the recovery shell with the
   candidate first8MiB SHA256 from verification.json. It validates four direct
   8MiB reads against the known image prefix, times three16MiB reads, and requires
   no new MMC errors. It never writes a block device.
4. Restore baseline-k156.img regardless of result; check Debian, DDR52, charging
   and normal services. If recovery cannot enumerate eMMC or expose USB, use the
   established hardware route to fastboot to restore #156; owner assistance may
   be needed. Do not advertise HS400 operational after this limited read test.

Future write testing, wider address coverage, cold boots, power transitions and
rootfs deployment require their own acceptance; they are not part of this first
read-only detour. No HS400 changes have been made to the production DT.


## Hardware outcome

- Candidate #158 booted into native recovery and exposed the USB serial shell.
  ADB did not return, as expected for recovery; the stock flasher's ADB wait
  timed out. This was not evidence of a Linux crash.
- HS400 DS tuning produced `phase error: [map:0000000000000000]`, then
  `Failed to get DLY1 delay!`, `Failed to tuning DS pin delay!`, and
  `mmc_select_hs400 failed, error -5`, on every initialization attempt.
- eMMC never enumerated. mmc0/ios ended at power off/clock0/legacy; only the
  microSD card was visible. No eMMC filesystem was mounted or written by Linux.
  The only partition written for deployment was boot_a via fastboot.
- No HS400 read benchmark or integrity acceptance was possible. Zero debugfs
  error counters do not override the explicit initialization failure.
- Battery87% in recovery; automatic charging progressed to topping_off with
  charger_on1, kill clear, watchdog_expiries0, temperature24.6C. Existing charger
  code and policies were unchanged.
- The owner reported an unexpected-restart/LK-kernel-crash warning and an older
  recovery screen. /proc/cmdline contains androidboot.bootreason=lk_crash and
  force_normal_boot1. Earlier normal-boot captures also contained lk_crash.
  Since vortex.recovery1 was deliberately forced, this is not an independent
  verification of unexpected-restart detection. No panic/Oops was observed in
  the collected current-boot diagnostics. Newer recovery mockups were not part
  of this candidate: its initramfs exactly matches the #156 build.

Logs: k158-recovery-status.log, k158-probe.log, k158-final-diagnostics.log,
flash-k158.log and restore-k156.log under artifacts/vortex-v3-hs400/.

A subsequent investigation must identify why the MT6739 HS400 command/data
path has no working DS phase. Compare the board's vendor HS400 path selection,
DS delay stages and clock/sample settings with mtk-sd; do not assume the
MT8173-specific hs400_tune flag enables generic support, borrow unrelated-board
calibration values, or force rootfs writes before read-only integrity passes.
The quick DT-only HS400 experiment failed; production DDR52 remains the choice.
The read-test script is future acceptance tooling, syntax-checked on the host;
it could not exercise HS400 I/O on this rejected candidate.


## Restore acceptance

#156 was restored successfully through fastboot and booted native Debian.
Live boot_a prefix again matched baseline-k156.img byte for byte. mmc0/ios
returned to8-bit DDR52 at47999984Hz/1.8V with every error counter0. Root was
mounted read-write normally; flip-ui, vortex-radios, NetworkManager and Bluetooth
were active, with zero failed units. Battery85%. The read-only test script's
recovery guard was exercised on this normal boot and correctly refused with
"Recovery required" before any test I/O. Post-restore charge startup was still
in its normal boot_wait interval; later charge status is recorded separately.

Correction to the preparation note: EXT_CSD was initially described as cached.
Inspection of mmc/core/block.c confirms that debugfs obtains it with a fresh
command. This was corrected above and in card-capabilities.json; the advertised
CARD_TYPE0x57 and the observed HS400 tuning failure are unaffected.
