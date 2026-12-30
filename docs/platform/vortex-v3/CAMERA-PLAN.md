# Vortex V3 camera on mainline Linux (roadmap Phase H)

Status, 2026-12-23: the camera clock and C2599 modules run on #181 (chip ID read on the phone; the 20 ms
power-up fix is built, not installed). A diagnostic probe (tests/kmod/camsv-tp) captured a test-pattern frame and a
sensor frame over CSI0 -> SENINF1 -> mux 2 -> CAMSV0 into memory, no IOMMU (see STATUS, December 23).

### Delivery: one device-tree flash, everything else modules (owner's choice, 2026-12-23)

- `build/targets/vortex-v3/vortex-v3-camera.dtsi` (included at the end of `vortex-v3.dts`) holds only hardware
  descriptions: I2C bus 2, the three camera LDOs, the MCLK pinmux, a camera clock node and the sensor.
- `kernel-patches/vortex-v3/camera/0001-vortex-v3-camera-modules.patch` adds two modules and no built-in code:
  `clk-mt6739-camera` (I2C2 bus gate and 24 MHz CAMTG, cells 0 and 1 of the camera clock node) and `c2599`.
  `kernel-camera.config` builds the media core as modules (`mc`, `videodev`, `v4l2-async`, `v4l2-fwnode`,
  `v4l2-cci`) plus `i2c-dev`.
- Proof that the kernel is #180's: the source tree equals the one #180 was built from apart from those camera
  files (`diff -r`); the `=y` options differ only by media-core switches that only the media modules read; the
  symbol table matches #180's name for name, and code moves only where the longer version string and the bigger
  device tree shift what follows; the device trees differ only by the camera nodes. The module tree is #180's
  plus the eight camera and media modules.
- Until `clk-mt6739-camera` is loaded the I2C bus waits for its clock, so a phone without these modules behaves as
  #180. With them installed, udev loads both at boot; `c2599` powers the sensor only to read its ID and while
  streaming.
- Build (2026-12-23, host only): `artifacts/vortex-v3-camera/k180cam/` with `VORTEX_ARTIFACTS` set to it,
  `KERNEL_UPSTREAM` set to #180's tree for `prepare-kernel.sh`, `KBUILD_BUILD_VERSION=180-camera`, then
  `make modules`, `build-wireless.sh`, `build-modules.sh`. Image sha256
  `a55179d28de70cfff400d587b49768218fe686a4168f7fb32483d6f4e44abb37` (whole boot_a with its AVB footer).
- On the phone, when the modem work is done and the owner approves: `vortex-kernel-modules-install.sh` with
  that directory, `vortex-flash-boot.sh` with the image, then `tests/test-camera-sensor.py EVIDENCE_DIR`. Every fact below names where it came from; "proven" means seen on hardware.

### First run on the phone (kernel #181, 2026-12-23)

- Kernel #181 (the modem thread's, flashed 2026-12-23) carries the camera device tree and modules. udev loads
  `clk-mt6739-camera` and `c2599` at boot; I2C bus 2 binds; pins 132/133 are in I2C mode and idle high; GPIO126 is
  CMMCLK0; CAMTG is set to 24 MHz; the rails and GPIOs follow the stock order. **The sensor NACKs** (`-6` reading
  0x0000) at one boot and on a retry; it answered at the next boot.
- **Correction (same day).** I first blamed the clock path: the stock HAL drives the CMMCLK0 pad through SENINF's
  TG1 divider (`SeninfDrvImp::setMclk1`, libcam.halsensor.so: SENINF_TOP_CTRL bits 10/11; SENINF_TG1_SEN_CK 0x204,
  CLKFL 5:0 / CLKRS 13:8 / CLKCNT 21:16, all 0 for 24 MHz; SENINF_TG1_PH_CNT 0x200, TGCLK_SEL 1:0 = 1, CLKFL_POL
  bit 2, PAD_PCLK_INV bit 6, CLKPOL bit 28, ADCLK_EN bit 31, after the DIS and ISP power domains and the IMG gates).
  A clock module doing that was built (commit 5269d6e1), but the next phone session showed the sensor answering
  with the original module too: the failures are intermittent with either module. Those SENINF facts are kept
  for the receiver driver (step 3); the clock module went back to the simple version (CAMTG only).
- **Real cause, measured on the phone:** the first I2C access comes too soon after power-up. With the stock 5 ms
  after MCLK, about one probe in three NACKs, whatever the power-off time (0.05 s to 2 s). A diagnostic build that
  retried every 1 ms needed 1 to 3 attempts on 26 power-ups, so the sensor answers within about 8 ms. `c2599` now
  waits 20 ms. The diagnostic build was loaded only for that test and removed; the phone was left on the installed
  modules.

### Status (2026-12-23 18:48Z): the camera works from the Camera app

Kernel: `vortex-camsv` (kernel-patches/vortex-v3/camera/0002; source build/targets/vortex-v3/kmod/vortex-camera,
`scripts/vortex-camera-module.sh patch` regenerates the patch) with videobuf2 and the c2599 fix, installed by
`scripts/vortex-camera-module.sh install` and loaded at boot. App: `flip-camera-v4l2` under the existing owner and
GUI (`tests/test-camera-app.py`). Next, in order: DT nodes for SENINF/CAMSV with the next flash (the driver then
drops its fixed addresses), libcamera (simple pipeline + soft ISP) for other programs, video recording, battery use.

### Proven on the phone: the capture recipe (2026-12-23, tests/kmod/camsv-tp)

What the real drivers must do, each step verified by a frame in memory:
- Power: SPM ISP domain on (DIS must be on), IMG gates larb2/CAM_SMI/CAM_CAM/SEN_TG/SEN_CAM/CAM_SV cleared,
  MMSYS smi_common gate cleared. senif_sel, scam_sel and mm_sel are already on at boot.
- SMI larb2: ports reset translated; clear SMI_LARB_NON_SEC_CON(8) bit 0 (CAMSV0 = M4U_PORT_CAM_SV0) for
  physical DMA. It resets when the ISP domain powers off, so set it on every power-up.
- CSI0 D-PHY at 0x11c10000 and SENINF1 NCSI2: the stock setSeninfCSI2 order (IES off, lane MIPI select, BG core,
  LDO core, lane LDOs, HSRX debug on, RX calibration 0x338/0x33c=0x1541, NCSI2_CTL lane mask | bit 4 | bit 16
  | bit 26, LNRD_TIMING 0x1500, INT_EN 0x80007fff). SENINF1_CTRL source 8.
- SENINF_TOP_MUX_CTRL nibble 2 = 0 (SENINF1 into mux 2); mux 2 (0x920) feeds CAMSV0. Mux: EN, PIX_SEL (two
  pixels), source 8, push 0x1f, flush 0x1b, FULL_WR_EN 2, then pulse the two mux resets.
- Test model: one per SENINF block (0x208 + 0x400 * n), feeding that block's mux only; source value 1.
- CAMSV0 (0x15009000): TG_SEN_MODE DBL_DATA_BUS + CMOS_EN, grab window, FMT_SEL RAW10 = 1, PAK RAW10 | two
  pixels, IMGO stride BUS_SIZE_EN | BUS_SIZE_32 | bytes per line, FBC with one buffer, IMGO_EN, VF_CON last.
  Output is MediaTek packed RAW10 (LSB first, 4 pixels in 5 bytes), not MIPI packing: V4L2 needs the MTK
  packed format (V4L2_PIX_FMT_MTISP_*10) or unpacking in libcamera.
- Sensor: stream on, wait about 300 ms, then arm the capture. 8x gain gave a usable picture in a dim room.

Next (drivers): SENINF and CAMSV as V4L2/media-controller drivers on BayLibre's ISP3.0 structure with the
recipe above, the C2599 bound to SENINF through the DT graph, and the DT nodes (seninf, camsv, larb2 power) in
the one shared DT flash. A small "mtk-larb-phys" helper replaces the M4U until mainline has MT6739 SMI.

### Receiver and capture: what to port (2026-12-23, research only)

- **CAMSV is the MT8365 one.** The stock MT6739 layout (`camera_isp.c`, stock DT) matches BayLibre's ISP3.0
  `mtk_camsv` (linux-media v8, 2025-01-22, not merged): CAMSV0 registers at 0x15009000 (FMT_SEL 0x04, INT 0x0c,
  SW_CTL 0x10, IMGO_FBC 0x1c), its IMGO DMA at 0x15009208 (CAMSV1's at 0x15009228), its TG at 0x15009400 (VF_CON 0x14,
  GRAB_PXL 0x18, GRAB_LIN 0x1c); CAMSV1 at 0x15009800 / TG 0x15009c00. IRQ: GIC SPI 220 (CAMSV0), level low. That
  driver can be ported with only clocks, power and DMA changed.
- **SENINF is the older ISP3.0 layout, not MT8365's.** Confirmed in libcam.halsensor.so (`SeninfDrvImp::init` sets
  bit 0 at 0x100/0x500/0x900 and bit 31 at 0x120/0x520/0x920/0xd20; TG1 at 0x200) and matching MT8163's HAL register
  map (public on GitHub; kept under `artifacts/vortex-v3-camera/ref`, reference only, never committed):
  SENINF_TOP_CTRL 0x000, SENINF1_CTRL 0x100, SENINF1_MUX_CTRL 0x120, SENINF_TG1_PH_CNT/SEN_CK 0x200/0x204,
  MIPI_RX_CON*_CSI0 0x300-0x350, SENINF1_NCSI2_CTL 0x3a0, SENINF2 at +0x400. The PHY analog block is
  mipi_rx_ana_csi0 at 0x11c10000. Plan: a new `mt6739-seninf` subdev using BayLibre's `mtk_seninf.c` structure and
  this register map, each write checked against `setSeninf1NCSI2`/`setSeninfCSI2` in the stock library.
- **DMA without an IOMMU.** Mainline has no MT6739 M4U/SMI. SMI larb2 (0x15001000) ports default to physical
  addressing when the MMU bit is clear; CAMSV then writes to a CMA buffer below 4 GiB. The IMG gate 0 (larb2) and
  MMSYS smi_common gate must be on. To be checked on the phone with a test-pattern frame (SENINF TG1 test model)
  before the sensor is involved.
- **Power and clocks:** DIS is already on at boot (PWR_STATUS bit 3); ISP (SPM 0x308, bit 5) is off; sequences and the
  IMG gates are in the correction above.

## 1. What the phone has

| Item | Value | Source |
|---|---|---|
| Sensors fitted | One rear camera, two possible parts: **C2599** (2 MP raw) or **BF2257** (BYD, 2 MP raw) as a second source | stock DT `cam0_enable_sensor = "c2599_mipi_raw bf2257_mipi_raw"`; stock kernel config `CONFIG_CUSTOM_KERNEL_IMGSENSOR` |
| Part in this unit | **C2599**, proven: the stock kernel read ID `0x20e` (+1 = `0x20f`) and chose `c2599_mipi_raw` | `VORTEXV3_LINUX/out/camera/native-probe.log` (2026-11-26, vendor 4.14 under Debian) |
| No front camera | only `cam0_enable_sensor` is set; `cam1` pins exist in the DT but no sensor list | stock DT |
| I2C | bus `i2c@11009000` (stock id 2, 400 kHz, open drain); the stock driver talks to **0x36** (8-bit `0x6c`). The DT's `camera_main@10` / `camera_sub@36` nodes are only placeholders. BF2257 would answer at **0x3e** (8-bit `0x7c`) | stock DT; disassembly of the stock driver |
| Supplies (MT6357) | AVDD `vcama` 2.5-2.8 V, DVDD `vcamd` 1.0-1.8 V, DOVDD `vcamio` 1.8 V (fixed); `vldo28` is wired as AF supply but the sensor is fixed focus | stock DT; mainline `mt6357-regulator.c` already has `ldo-vcama`, `ldo-vcamd`, `ldo-vcamio18` |
| GPIOs | reset GPIO29, power-down GPIO30 (both plain outputs) | stock DT pinctrl `cam0_rst0/1`, `cam0_pnd0/1` |
| MCLK | GPIO126 function 1 (CAM_CLK0), 24 MHz from `CLK_TOP_CAMTG_SEL` | stock DT; `SensorClockFreq = 24` in the stock driver |
| Link | MIPI CSI-2, **1 data lane**, CSI0 (`mipi_rx_ana_csi0@11c10000`) | stock driver `get_info` (`SensorMIPILaneNumber = 0`) |
| Mode | one mode, **1600x1200 RAW10, Bayer RGGB** after the driver's mirror+flip (`0x0101 = 0x03`), 30 fps | stock driver `get_resolution`, `get_info` (`SensorOutputDataFormat = RAW_R`), `set_max_framerate` |
| Timing | pixel clock 90 MHz, line length 2440, frame length 1232 (= 29.9 fps), max frame length 0x7fff | constants in `set_max_framerate` |
| Exposure | lines in `0x0202/0x0203`, clamped to [4, frame_length - 8]; frame length in `0x0340/0x0341` | `set_shutter` |
| Streaming | `0x0100 = 0x01` on, `0x00` off; soft reset `0x0103 = 0x01` | `open`, `feature_control` |

The C2599 register map is SMIA-like (16-bit addresses, 8-bit values). No public datasheet was found; the
gain registers are not yet decoded (the stock gain path computes its values at run time).

### Recovering the stock driver

The stock kernel was built with both sensor drivers, but their sources are not in the vendor tree
(`sources/mtk-vendor-4.14` has only ov13870/ov8856 for mt6739). `tools/vortex-camera-extract.py` rebuilds the
programming from the stock boot image:

```
python3 -I tools/vortex-camera-extract.py \
    ~/Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump/boot_a_stock.img \
    artifacts/vortex-v3-camera/stock-sensor
```

It unpacks the ARM32 kernel, rebuilds kallsyms (54,745 symbols), disassembles each sensor function with
`arm-none-eabi-objdump` and prints every `iWriteRegI2C` write in order. Result: C2599 `open` = 86 writes
(reset, PLL, timing, MIPI, black level, then stream off); BF2257 `open` = 51 writes plus mode writes in
`control`. The output stays under `artifacts/` (stock-derived, not tracked); the driver will carry the table as a
GPL register sequence like any mainline sensor driver.

## 2. What mainline 6.18 has, and what it lacks

| Block | Stock (4.14) | Mainline 6.18 | Gap |
|---|---|---|---|
| Sensor | `imgsensor` built-in C2599 driver behind `/dev/kd_camera_hw` | nothing | new V4L2 subdev driver `c2599.c` (CCI helpers, runtime PM, controls) |
| CSI-2 receiver (SENINF + MIPI RX analog) | programmed **from userspace**: `SeninfDrvImp` in `libcam.halsensor.so` maps `0x15008000` and `0x11c10000` | nothing for MT6739; the BayLibre "MediaTek ISP 3.0" series (SENINF + CAMSV for MT8365, v8 January 2025) is not in 6.18 | new SENINF subdev; register sequence from the blob and from a register dump of the stock HAL while it streams |
| Raw capture DMA | CAM P1 (IMGO) or CAMSV `0x15009000`, IRQ 220; register names in GPL `cameraisp/src/mt6739/camera_isp.c` | nothing | CAMSV video device (vb2 dma-contig), the simplest path that writes sensor data to memory without the ISP |
| ISP (demosaic, 3A) | proprietary HAL + tuning | none | **libcamera software ISP** (`simple` pipeline handler: debayer, AWB, AGC on the CPU) |
| Power domain (ISP MTCMOS) | `scpsys` | no MT6739 scpsys driver | minimal power-domain provider for the ISP domain (or bring-up clocks/regulators the way display does now) |
| Clocks | `CLK_TOP_CAMTG_SEL`, `SENINF_SEL`, IMG gates `CAM_SMI/CAM/SEN_TG/SEN_CAM/CAM_SV` | `clk-mt6739-bringup.c` has none of these | add topckgen muxes and IMGSYS gates |
| SMI larb2 / M4U | IOMMU translation | no MT6739 SMI or IOMMU driver | keep the larb2 ports in physical-address mode (RAM is below 4 GiB) |
| I2C bus 2 | `mediatek,i2c` | `i2c-mt65xx` exists; bus 2 not in our DT | DT node + clocks |

## 3. Target architecture (standard interfaces only)

```
c2599 (V4L2 subdev, I2C 0x36) --CSI-2 1 lane--> mt6739-seninf (subdev) --> mt6739-camsv (/dev/videoN, RAW10)
                         media controller graph: /dev/media0
userspace: libcamera simple pipeline + software ISP --> qcam / cam / GStreamer libcamerasrc / our camera app
```

The phone's GUI camera app (`build/gui/camera.c`) talks to an owner process over `flip-camera-protocol.h`; on
the Vortex that owner gets a libcamera backend instead of the stock HAL.

## 4. Steps, each with its acceptance test

Each step is a loadable module where possible, so testing needs no reflash until DT changes are batched.

1. **DT + power for the sensor.** I2C bus 2, MT6357 `vcama/vcamd/vcamio18`, reset/power-down GPIOs, CAMTG
   clock and MCLK pinmux.
   *Accept:* on the phone, a test module powers the sensor up in the stock order and reads `0x0000/0x0001 =
   0x020e` over I2C at 0x36; `i2cdetect -y 2` shows 0x36 only while powered. Power off leaves all three rails off
   (regulator summary).
2. **`c2599` sensor driver.** V4L2 subdev with the recovered init table, 1600x1200 SRGGB10, `V4L2_CID_EXPOSURE`,
   `VBLANK`, `HBLANK`, `PIXEL_RATE` (90 MHz), `LINK_FREQ`, `HFLIP/VFLIP`, analogue gain once decoded; runtime PM.
   *Accept:* binds from DT; `v4l2-compliance -u /dev/v4l-subdevN` clean; streaming on/off toggles `0x0100`.
3. **Golden register dump (needs a stock boot, Mike approves).** Boot the stock 4.14 kernel and let the stock HAL
   stream (as done on 2026-11-26), then read SENINF `0x15008000`, MIPI RX `0x11c10000`, CAMSV `0x15009000`, CAM
   `0x15004000` and the CAMTG clock registers.
   *Accept:* a dated dump under `artifacts/vortex-v3-camera/` with the stream settings recorded; at least two
   dumps agree.
   *Alternative without a reflash:* decompile `SeninfDrvImp::setSeninfForCSI2` and its helpers in
   `libcam.halsensor.so` (ARM32, exported C++ symbols).
4. **SENINF + CAMSV drivers.** Modelled on the BayLibre ISP 3.0 structure (subdev + video device,
   media-controller links, vb2-dma-contig), registers from step 3 and `camera_isp.c`.
   *Accept:* `media-ctl -p` shows sensor -> seninf -> camsv; `v4l2-ctl --stream-mmap --stream-count=100`
   delivers 100 frames at about 30 fps with no overflow interrupts; a raw frame debayered on the computer shows
   a real scene.
5. **libcamera.** Run `cam -c1 --capture=10 --file` and `qcam` with the simple pipeline handler and software ISP;
   add a sensor helper (`CameraSensorHelper` gain model) and a tuning file.
   *Accept:* a correctly exposed and white-balanced JPEG of a test scene in daylight and indoor light; AE settles
   within 1 s; CPU cost and preview fps on the A53 recorded.
6. **Product integration.** libcamera backend for the GUI camera owner, preview on the internal display, shutter
   key, saving into the gallery, lid close and suspend stop the stream and power the sensor off.
   *Accept:* `tools/acceptance/phone-journey` camera journey on the phone, captures committed under
   `screenshots/`; idle current with the camera closed unchanged.

## 5. Open questions and risks

- MIPI link frequency is not stated by the stock driver; derive it from the PLL writes (`0x0400-0x0407`) and
  confirm with the SENINF settle values from step 3.
- The C2599 vendor is not identified publicly; analogue/digital gain registers need the stock `set_gain` path
  (inlined into `feature_control`) decoded.
- Whether the ISP power domain and larb2 are left on by the bootloader is unknown; if not, step 1 grows a
  minimal scpsys provider.
- Software ISP throughput at 1600x1200 on a quad A53 may limit preview; a 800x600 binned or cropped preview
  mode may be needed (would have to be designed, the stock driver has one mode).

## 6. Rules that apply

Mike approves every flash and every stock boot. Calibration partitions are never touched. Stock files and
everything extracted from them stay under `artifacts/`. Builds use at most `nproc - 2` cores.
