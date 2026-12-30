# Vortex V3 Hardware Support Matrix

Implementation states per `DIRECTIVES.md` Section 21:
`Not investigated` | `Hardware identified` | `Implementation in progress` | `Compiles successfully` | `Driver initializes` | `Partially functional` | `Functional on physical hardware` | `Regression-tested` | `Blocked`

| Subsystem | Hardware Identification | Vendor Kernel (4.14.186 armv7l) | Mainline Kernel (6.9-rc5+ arm64) | Firmware / Notes |
| --- | --- | --- | --- | --- |
| SoC & CPU | MediaTek MT6739 (4× Cortex-A53) | Functional on physical hardware | Functional on physical hardware (4 cores validated) | Stock kernel runs 32-bit `armv7l`; LK boots 64-bit `aarch64` kernels |
| RAM | 2 GiB (1,965,208 kB reported) | Functional on physical hardware | Functional on physical hardware | Low 192 MiB tested in early AArch64 smoke tests |
| Internal eMMC | 16 GB eMMC (`mmc0`, `15,758,000,128` B, 46 GPT partitions) | Functional on physical hardware | Not investigated | `p45` `userdata` = 11.54 GiB (`PARTUUID=3645e6a3-a7e3-19b2-4941-172c10190eef`) |
| microSD | `mmc1` (MSDC1) | Functional on physical hardware | Partially functional (4-bit read works; CMD24/25 write fails) | Currently hosts Debian root on `/dev/loop0` |
| USB Gadget / ADB | MediaTek MUSB (`0e8d:201c`) | Functional on physical hardware | Compiles successfully | Authenticated FunctionFS `adbd` + ACM serial, run by `vortex-adb-gadget` (back 1 to 2 s after a USB drop). File transfer, networking and tethering beside it work with a Linux desktop ([USB.md](USB.md)) |
| Internal LCD | 240×320 32-bpp `mtkfb` (`/dev/fb0`, pan required) | Functional on physical hardware | Not investigated | Driven by `vortex-fb-console` and `vortex-phosh-fb` |
| External LCD | 128×128 ST7789 SPI (`spi0.0`, `/dev/sub_lcm`) | Functional on physical hardware | Not investigated | Verified 128×128 RGB565 hex protocol |
| GPU | PowerVR GE8100 (`pvrsrvkm`, `/dev/dri/renderD128`) | Partially functional (OpenCL probe passes) | Not investigated | Needs `rgx.fw` / `rgx.sh`; no KMS connectors |
| Keypad | `mtk-kpd` (`/dev/input/event0`, 29 keys) | Functional on physical hardware | Not investigated | T9 multi-tap, D-pad, volume, power, camera, action verified |
| Lid Hall Sensor | `HALL` (`/dev/input/event1`, close=56, open=100) | Functional on physical hardware | Not investigated | Momentary EV_KEY transitions; initial state not queryable |
| Wi-Fi | MediaTek WCN (`wlan0`, vendor WMT/WLAN modules) | Partially functional (link works; DNS had stale `168.63.129.16`) | Not investigated | Uses handset-matched vendor modules & firmware |
| Bluetooth | MediaTek STP (`/dev/stpbt`) | Partially functional (raw HCI responds; `CONFIG_BT=n`) | Not investigated | Stock 4.14 lacks `CONFIG_BT` for BlueZ |
| Cellular Modem | MediaTek CCCI (`MOLY.LR12A.R3.MP.V228.P4`, `ttyC0`, `ccmni1`) | Partially functional (LTE reg & raw-IP data verified) | Not investigated | Calls, SMS, VoLTE, VoWiFi not yet verified |
| Battery & Charger | MT6357 PMIC (`/sys/class/power_supply/{battery,usb,charger,ac}`) | Partially functional (voltage/status live; `capacity=-1`) | Not investigated | Stock kernel expects Android `fuelgauged` for SOC % |
| Audio | MediaTek ASoC (`mt-snd-card`, 31 PCM devices) | Driver initializes (PipeWire falls back to Dummy Output) | Not investigated | Needs ALSA UCM / mixer routing from `tinymix.txt` |
| Vibration | `odm:vibrator@0` (`/sys/class/leds/vibrator`) | Driver initializes | Not investigated | Needs permissions / `feedbackd` integration |
| Camera | C2599 2 MP raw, I2C bus 2 at 0x36, 1-lane CSI-2 (BF2257 is the second source) | Stock imgsensor + userspace SENINF; sensor ID read 2026-11-26 | No driver yet | [CAMERA-PLAN.md](CAMERA-PLAN.md) |
