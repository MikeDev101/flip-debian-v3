# Vortex V3 platform

Status: experimental hardware bring-up.
Last updated: 2026-12-08. Out of date in places: start with INDEX.md.

## Objective

Port flip-debian to the Vortex V3 using a maintained,
mainline-derived Linux kernel and native Debian userspace.

Reuse the existing LVGL phone interface, applications and
portable service infrastructure. Replace device-specific
dependencies where necessary.

## Hardware

- MediaTek MT6739 SoC
- Quad-core ARM Cortex-A53
- 2 GiB LPDDR3
- 16 GB eMMC
- PowerVR GE8100 GPU
- MediaTek MT6357 PMIC
- 240x320 internal ST7789P3 LCD
- 128x128 external SPI LCD
- Physical numeric keypad and navigation buttons
- Hall-effect lid sensor
- LTE modem, Wi-Fi and Bluetooth

## Current kernel

Linux 6.18.67, AArch64, with ARM32 userspace compatibility.

Debian 13 ARMHF runs natively from internal eMMC.
No Android host OS or SD card is required.

## Hardware status

| Subsystem | Status |
|---|---|
| CPU and memory | Working |
| Native Debian / systemd | Working |
| Internal eMMC | Working, conservative timing |
| USB serial | Working |
| Authenticated ADB | Working |
| Internal DRM/KMS display | Working |
| External DRM/KMS display | Working |
| Internal LCD RDMA | Working, approximately 29.3 FPS |
| Internal RGB565/XRGB8888 | Working |
| Internal LCD backlight | Working, levels 0-8; set in Settings > Display & Home |
| Ambient light sensor | None fitted, going by the stock kernel and device tree |
| External LCD backlight | Working, on/off |
| Matrix keypad | 27 keys validated |
| PMIC keys | Working, final mapping pending |
| Hall sensor | Working |
| Standard SW_LID events | Working |
| PMIC communication | Working, incomplete integration |
| Hardware reboot/poweroff | Incomplete |
| CPU frequency scaling | Pending |
| Deep idle and suspend | Processor sleep states checked on the phone (#182, #183), on at every boot with their watchdog; frequency scaling works on #183, saves nothing measurable, stays off; system sleep pending ([SUSPEND.md](SUSPEND.md)) |
| Battery and charging | Automatic charging with a kernel safety loop and kill switch runs on the phone (#152), from a computer or a battery pack; charge to full not yet verified. See AUTOMATIC-CHARGING.md |
| Wi-Fi | Working from test modules; not installed on the system |
| Bluetooth | Partly, from test modules: power, BR/EDR and LE scans beside Wi-Fi; pairing and audio untested |
| Cellular modem | Pending |
| SMS | Receiving and sending connected to the interface (2026-12-21); no text received yet. The owner sent one in an earlier test |
| MMS/VoLTE/VoWiFi | Pending |
| Audio | Pending |
| Vibration | Pending |
| Camera | Works (verified on the phone, 2026-12-23): Menu > Camera shows a live preview with automatic exposure and colour balance, OK saves a 1200x1600 JPEG to DCIM/Camera, Gallery opens it, Back turns the camera off. Kernel side: C2599 sensor, CSI0/SENINF/CAMSV capture driver (`vortex-camsv`, V4L2 + media controller, 30 fps SRGGB8) and videobuf2 as modules, installed under `updates/vortex-camera` and loaded at boot; in kernel-patches/vortex-v3/camera for the next kernel. App side: `flip-camera-v4l2`. Not yet: libcamera, video recording, focus (fixed-focus module), flash, front camera. Plan: [CAMERA-PLAN.md](CAMERA-PLAN.md) |
| GPU acceleration | Pending |
| flip-debian GUI integration | Pending |

## Userspace interfaces

Internal display:
  /dev/dri/by-path/platform-1400b000.display-dma-card

External display:
  /dev/dri/by-path/platform-1100a000.spi-cs-0-card

Internal backlight:
  /sys/class/backlight/inner-lcd-backlight/

External backlight:
  /sys/class/backlight/outer-lcd-backlight/

Input device names:
  mtk-pmic-keys
  mt6739-keypad
  vortex-lid-switch

The lid switch reports EV_SW / SW_LID, with a value of
1 indicating closed and 0 indicating open.

Use stable device identities rather than assuming fixed
DRM card numbers or evdev event numbers.

## Display policy

The internal LCD is the primary graphical display.

The external LCD initially remains a diagnostic and
recovery display. Eventually it will provide the normal
closed-phone interface.

Display DMA acceleration is operational. This does not
mean that PowerVR 3D acceleration is available.

## Storage and recovery

The native Debian root filesystem resides on mmcblk0p45.

Other eMMC partitions are protected read-only during
normal Linux operation.

Original Android backups remain outside this repository.
Do not overwrite GPT, bootloader, modem calibration,
security or metadata partitions.

Full physical Android restoration has not been tested.

## Known limitations

Several drivers depend on bootloader-initialized hardware
state. Clock, power-domain and regulator ownership remain
incomplete.

Panel sleep/wake and system suspend are not yet validated.

Lid-triggered systemd suspend is disabled during bring-up.

The existing TCL Flip 2 installation, recovery and radio
scripts must not be run unchanged on the Vortex V3.

Do not install TCL-specific proprietary firmware on the
Vortex V3.

This device is not yet suitable as a daily-driver phone
or for emergency communications.

## Building

See [BUILD.md](BUILD.md) for the Vortex-specific kernel
build architecture and local input requirements.

## Next steps

1. Reproduce and validate the imported kernel build.
2. Complete panel sleep/wake and display power controls.
3. Enable and validate CPU idle and tickless operation.
4. Implement RTC wakeup and safe suspend/resume.
5. Complete battery, charging and hardware poweroff/reboot.
6. Implement CPU frequency and power-domain management.
7. Integrate the LVGL DRM/KMS backend and input handling.
8. Bring up an isolated flip-debian UI session.
9. Bring up audio, vibration, Wi-Fi and Bluetooth.
10. Port the modem and telephony infrastructure.
