# Vortex V3 platform

MediaTek MT6739, arm64 kernel 6.18.67, Debian 13 arm64. What works is in the [main README](../../../README.md#what-works).

The kernel is in [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3). Many of the pages below were written
while it was part of this tree: paths under `kernel-patches/`, `modules/`, `build-kernel.sh`, `prepare-kernel.sh`,
`build-modules.sh`, `build-wireless.sh`, `scripts/vortex-ccci-module.sh` and `*.dts*` are not in this repository, and
neither are the logs and images under `artifacts/`. Kernel numbers (#155, #190) are private builds of that kernel.

## Current

| Page | About |
|---|---|
| [IMAGE.md](IMAGE.md) | Inputs, build, installation |
| [AUTOMATIC-CHARGING.md](AUTOMATIC-CHARGING.md), [CHARGING-ONLY-MODE.md](CHARGING-ONLY-MODE.md) | Charging, its safety limits, charging while off |
| [UNIFIED-RECOVERY.md](UNIFIED-RECOVERY.md), [ANDROID-RESTORE.md](ANDROID-RESTORE.md) | Recovery, going back to Android (not tried) |
| [MODEM-KERNEL-INTEGRATION.md](MODEM-KERNEL-INTEGRATION.md) | The modem, its services and the network |
| [VOLTE-MAINLINE-PLAN.md](VOLTE-MAINLINE-PLAN.md), [VOLTE-SPEECH-PLAN.md](VOLTE-SPEECH-PLAN.md), [VOWIFI-PLAN.md](VOWIFI-PLAN.md), [VOLTE-BENCH.md](VOLTE-BENCH.md) | Calls over LTE and Wi-Fi |
| [BLUETOOTH-USERSPACE.md](BLUETOOTH-USERSPACE.md), [BT-CALL-AUDIO.md](BT-CALL-AUDIO.md) | Bluetooth audio, files, tethering; calls on a headset or in a car |
| [SHARING.md](SHARING.md), [USB.md](USB.md) | Hotspot and tethering; USB |
| [CAMERA-PLAN.md](CAMERA-PLAN.md) | Camera |
| [GRAPHICS.md](GRAPHICS.md) | Screens, page slides, the graphics chip |
| [SUSPEND.md](SUSPEND.md) | Sleep and power use |

## History

Plans, measurements and reports of the bring-up in December 2026. Their state is that of their date.

[AUDIO-DIGITAL-PATH](AUDIO-DIGITAL-PATH.md), [BOOT-AND-CHARGE-SUMMARY-20261221](BOOT-AND-CHARGE-SUMMARY-20261221.md),
[BOOT-FIRMWARE-PLAN](BOOT-FIRMWARE-PLAN.md), [BOOT-SPLASH](BOOT-SPLASH.md),
[CHARGING-HANG-BACKSTOPS](CHARGING-HANG-BACKSTOPS.md), [CHARGING-VALIDATION-PLAN](CHARGING-VALIDATION-PLAN.md),
[DIRECTIVES](DIRECTIVES.md), [DISPLAY-POWER](DISPLAY-POWER.md), [EMMC-HS400](EMMC-HS400.md),
[HARDWARE-MATRIX](HARDWARE-MATRIX.md), [KEYPAD-LIGHT](KEYPAD-LIGHT.md), [LK-CHARGING-BOOT](LK-CHARGING-BOOT.md),
[memory-stability-recovery](memory-stability-recovery.md), [MODEM-AUDIO-PLAN](MODEM-AUDIO-PLAN.md),
[MODEM-BRINGUP-PLAN](MODEM-BRINGUP-PLAN.md), [RTC](RTC.md), [SHUTDOWN](SHUTDOWN.md),
[VENDOR-CHARGER-PORT-PLAN](VENDOR-CHARGER-PORT-PLAN.md), [WIRELESS-CONNECTIVITY-PLAN](WIRELESS-CONNECTIVITY-PLAN.md)
