# LK charging-origin boot observation — 2026-12-18

This records one passive observation after the owner left the handset off and
then booted it from LK's charging state. No boot/recovery policy was changed.
The kernel is still #163. The phone entered full Debian userspace; a native
charging-only recovery mode has **not** been implemented or verified.

## What this boot exposed

The effective `/proc/cmdline` includes:

```text
androidboot.bootreason=usb
androidboot.force_normal_boot=1
vortex_ccci.lk_info=0x9fff0000,0xac0,20,3
```

There is **no** `androidboot.bootmode=` token. Earlier recorded development
boots exposed `androidboot.bootreason=lk_crash`; do not carry that old value
forward as the current boot reason. The kernel log reports original LK
`x0=0x44000000`, with x1/x2/x3 zero.

The embedded live DT `/chosen` exposes only `bootargs`, `linux,initrd-start`,
`linux,initrd-end`, `name`, and `stdout-path`. Its `bootargs` contains the fixed
kernel arguments, without the two appended Android boot flags. No `atag,boot`,
`atag,bootmode`, `boot-mode`, `bootmode`, or `mediatek,bootmode` property was
exposed. The initial `/proc/bootconfig` read returned no content.

This agrees with the existing `arch/arm64/kernel/setup.c` change in
`kernel-patches/vortex-v3/0001-vortex-v3-bringup.patch`: it reads LK's original
FDT and appends three selected bootargs keys to `boot_command_line`, rather
than importing all LK chosen properties into the embedded DT. Reading only
`/sys/firmware/devicetree/base/chosen/bootargs` therefore misses these flags.
LK's raw FDT was **not** mapped/dumped in this turn.

## Current recovery selection

`build/targets/vortex-v3/initramfs/vortex-arm64-emmc` currently requests recovery
for explicit `vortex.recovery=1` / `androidboot.bootmode=recovery`, a bootreason
without `androidboot.force_normal_boot=1`, or the keycheck path. This boot's
`force_normal_boot=1` makes the bootreason-only condition false. It is not
proof that a charging-only branch already exists.

The local vendor source enum in
`/home/user/Documents/VORTEXV3_LINUX/sources/mtk-vendor-4.14/drivers/misc/mediatek/include/mt-plat/mtk_boot_common.h`
defines `KERNEL_POWER_OFF_CHARGING_BOOT=8` and
`LOW_POWER_OFF_CHARGING_BOOT=9`. Those are reference values, **not observed
modes on this boot**. Do not equate `usb` with either numeric mode.

After safe recharging, future work should preserve/validate LK's actual boot
mode separately from boot reason, compare a normal USB-assisted power-on with
a charging-origin boot, and only then select a minimal native charging recovery
path. Keep explicit recovery/key overrides, charger safety, manual normal-boot
exit and crash recovery distinct. Do not repeat completed charger electrical
characterization or change PMIC/EMI permissions for this investigation.

Design for that path, 2026-12-21: [CHARGING-ONLY-MODE.md](CHARGING-ONLY-MODE.md).

## Modem handoff differs on this boot

```text
vortex-ccci 10014000.modem: LK smem_layout tag missing (-2)
```

The modem state sysfs node and coexistence debugfs file are absent; the native
probe did not complete. The fixed `vortex_ccci.lk_info` token is still present,
but its presence does not establish valid LK metadata. Possible boot-path
variation in the original modem-info property/tag count/location needs a later
read-only audit. Missing metadata alone does not establish whether LK loaded
the modem image. Do not substitute guessed tags, reuse stale shared memory,
force a probe, or bypass the driver's tag validation.

The earlier normal-boot #163 LTE-registration/coexistence acceptance remains
historical valid evidence, not a statement about this boot. A reboot also
clears RAM-backed stock service/calibration copies. Do not attempt the modem
start helper on this boot until battery recovery and a valid LK handoff are
established; it would otherwise fall back to LKM loading despite the built-in
module already existing without a bound device.

## Battery cutoff and actions

At the observation the phone reported **0%**, below the mandatory25% development
cutoff. Native charger telemetry was valid: charging/auto1/charger_on1, kill0,
VBUS4.686V, VBAT3.653V, about358mA gauge current and23.1°C. Reset classification
was `power_loss_or_first_boot`. No fuel-gauge recalibration was attempted;
possible re-estimation is not permission to disregard the reported cutoff.

Hardware development/tests stopped. No reboot, flash, modem start, radio toggle,
partition write, charging override or suspend was performed. Existing native
automatic charging remained active. Historical policy requested vendor-kernel
recharge at cutoff, but the old4.14 armhf boot path is incompatible with the
current arm64 userdata; do not blindly flash it. Resolve any recharge transition
through a known-compatible recovery path without bypassing the cutoff. The
currently active native charger was not replaced in this documentation task.

Safe structured observation:
`docs/validation/vortex-v3-k163-lk-charging-boot-20261218.json`.
