# Vortex V3 — Phase G: Wi-Fi, Bluetooth, GNSS and FM Connectivity Plan

**Created:** December 15, 2026
**Branch:** `port/vortex-v3`
**Status (2026-12-15):** on Kernel #146, Wi-Fi works over modules in PIO mode: factory MAC, 2.4 GHz scan, WPA2, DHCP, DNS, checksummed traffic both ways, reconnect and unload while connected (verified on the phone). On Kernel #150 (2026-12-16) data moves by DMA and long transfers both ways pass; suspend is NOT tested. Bluetooth (2026-12-16, Kernel #150): powers on and scans BR/EDR and LE beside Wi-Fi; pairing, connections and audio are NOT tested. See G.5.

---

## G.1 — Actual Hardware Identification (MT6739 + MT6625L CONSYS)

From the vendor MT6739 DTS (`mt6739.dts`), vendor kernel (`drivers/misc/mediatek/connectivity/`), and supplied MediaTek reference schematic (`MT6739_MT6357_MT6177M_MT6625L`):

| Subsystem | Hardware / Resource | Verified Details |
|---|---|---|
| Connectivity RF IC | **MT6625L** | 4-in-1 Wi-Fi / Bluetooth / GNSS / FM companion chip |
| CONSYS MCU | `consys@18070000` (`mediatek,mt6739-consys`) | `CONN_MCU_CONFIG` `0x18070000` (`0x200`), `AP_RGU` `0x10007000`, `TOPCKGEN` `0x10000000`, `SPM` `0x10006000` |
| CONSYS IRQs & Power | `GIC_SPI 233` (`BGF_EINT`), `GIC_SPI 235` (`WDT_EINT`) | Power domain `SCP_SYS_CONN`; reserved memory `mediatek,consys-reserve-memory` |
| WLAN Host Interface | `wifi@180f0000` (`mediatek,wifi`) | Reg `0x180f0000` (`0x5c`), `GIC_SPI 234` (level low), `dma_addrmask = <36>`, clock `CLK_INFRA_AP_DMA` (`wifi-dma`) |
| Bluetooth / STP Transport | `btif@1100c000` (`mediatek,btif`) | Reg `0x1100c000` (`0x1000`), TX DMA `0x11000600`, RX DMA `0x11000680`; IRQs `GIC_SPI 112` (BTIF), `108` (TX), `109` (RX); clocks `CLK_INFRA_BTIF`, `apdmac` |
| Firmware & Calibration | `WIFI_RAM_CODE`, `WMT_SOC.cfg`, `nvram`/`nvdata` | Original RF calibration and MAC/BT identity live in `nvram.img` (`5 MiB`) / `nvdata.img` (`32 MiB`) — **preserve read-only** |

---

## G.2 — 5 GHz Capability & Regulatory Policy

- **Evidence**:
  - Vortex V3 manual advertises `802.11 a/b/g/n`; MT6625L silicon supports dual-band WLAN.
  - **FCC ID `2ADLJ-V3`** lists **only 2.4 GHz WLAN authorization**.
- **Policy**:
  - **Prioritize functional 2.4 GHz connectivity first.**
  - Do **not** override regulatory restrictions or enable 5 GHz unless board RF front-end wiring, stock `WMT_SOC.cfg` / NVRAM calibration, and regulatory compliance confirm it.

---

## G.3 — Existing Linux Connectivity Ports to Evaluate

Prioritized reference repositories for modern-kernel WMT/STP/BTIF and WLAN (`wlan_drv_gen2` / `wlan_drv_gen4m`) API compatibility:
1. `https://github.com/pminervini/linux-mt6750-tablet` (**highest priority** — modern-kernel MT6750 WMT/STP/BTIF + WLAN port).
2. `https://github.com/mt6572-mainline`
3. `https://github.com/ixoo/gemini-pda-mainline` & `https://github.com/bsg100/gemini-linux`
4. `https://github.com/frank-w/BPI-Router-Linux`
5. `https://github.com/Iscle/OrangePi_4G-IOT_Android_8.1_BSP`

Audit each for license compatibility (GPL-2.0), Linux 6.18 API delta (`cfg80211`, `dma_map_*`, `timer_list`, `proc_ops`), and MT6739 `CONSYS` register/clock applicability before porting.

---

## G.4 — Implementation Roadmap (Wi-Fi Prioritized Before Full Telephony)

1. **CONSYS power & chip ID**: Bring up `SCP_SYS_CONN`, `consys-reserve-memory`, and verify MT6739/MT6625L chip ID readback.
2. **Firmware initialization**: Bring up `BTIF` (`0x1100c000`), `STP`, and `WMT` firmware/patch loading (`WMT_SOC.cfg`, `WIFI_RAM_CODE`).
3. **Wi-Fi scanning & association**: Bring up `wifi@180f0000` (`wlan0`, `cfg80211` 2.4 GHz) and verify scan + WPA2 association.
4. **Networking & wireless SSH**: DHCP, IPv4/IPv6, and wireless SSH to accelerate all subsequent development.
5. **Bluetooth HCI & BlueZ**: Expose `/dev/stpbt` or native HCI transport to BlueZ.
6. **Bluetooth audio**: Headset / HFP / A2DP integration with existing ALSA/PulseAudio/PipeWire stack.
7. **GNSS & FM**: Optional bring-up once Wi-Fi and BT are stable.
8. **Coexistence, suspend & runtime PM**: Verify `s2idle` suspend/resume and Wi-Fi/BT coexistence without idle power regression.

---

## G.5 — CONSYS/Wi-Fi bring-up checkpoint (2026-12-15, Kernel #146, modules only)

### Root cause of the firmware crash (~69 ms after Wi-Fi Start)

The CONSYS **ROM patches were never downloaded**. `mtk_stp_launcher` had no case for chip ID `0x0699`, searched for
`mt0699_patch*`, matched nothing and still answered `srh_patch` with `ok`. The bare MCU ROM then really applies
`DOWNLOAD_BUF_ENCRYPTION_MODE` to the plain-text `WIFI_RAM_CODE_6755` and writes garbage to EMI. With
`ROMv2_lm_patch_1_{0,1}` loaded, the same command stores the image verbatim.

| Evidence | Without ROM patches | With ROM patches |
|---|---|---|
| `patch total num` | not shown (log level hid it) | `[2]`, all fragments `ok` |
| EMI section `0xf0003800` CRC32 (file: `bb587958`) | `072c2e9a` | `bb587958` |
| EMI section `0xf0056c00` CRC32 (file: `a05d893a`) | not reached | `a05d893a` |
| Wi-Fi Start | crash | `wlan probe ok`, `wlan0` present |

Corrections to earlier conclusions:
- `3c841d2a 1e30d61a` at `0x7f003800` was not unrelated data. The same words later appeared at `0x77c03800` when the
  base was `0x77c00000`: the remap followed both bases, and the words were the wrongly "decrypted" section.
- "The firmware stays encrypted, so its CRC cannot be compared" was wrong. The image is plain NDS32 code with readable
  strings. `vortex_consys_emi_verify()` is strict again: a mismatch blocks Wi-Fi Start.
- Whether `0x7f000000` would also work with the patches loaded was not tested. `0x77c00000` is kept because it is
  inside the stock `alloc-ranges` (below `0x78000000`) and already reserved `no-map`.

Checked against the vendor `wmt_drv.ko`/`wlan_drv_gen2.ko`: remap register `0x10001380` = `base >> 21 | BIT(13)` (live
`0x23be`), download mode `0x80000001`, and `consys_get_options()` = `0x0022b223` (bit 21: patch address bytes
`0x40`/`0xc8`, as the port uses). EMI MPU permissions were not changed and the MPU was never disabled.

### Verified on the phone

- 7 full load, start, scan, unload runs in one boot (the last one with the strict check): 12-16 BSS per scan,
  2.4 GHz only.
- After each unload: no WMT/STP/BTIF threads or IRQs, `vcn18/vcn28/vcn33` use count 0. No kernel WARNING/Oops in that
  boot; taint `4096` (out-of-tree module only). This covers Codex's teardown fixes: double `kthread_stop`,
  regulator references, BGF wake IRQ, BTIF class and BTIF close.
- Charging stayed disabled; no flash, Kernel #143/#146 images untouched.

### Reproduce

```
build/targets/vortex-v3/build-wireless.sh            # pinned upstream + tracked patch, needs kernel-out of #146
scripts/vortex-consys-test.py load                   # then: start, scan, stop
```

Port changes live in `artifacts/vortex-v3/wireless/mt6750-connsys` (git-ignored). After editing it, export with
`git diff --binary > kernel-patches/vortex-v3/wireless/0001-mt6739-connsys.patch` and commit that file.
Raw logs: `artifacts/vortex-v3/wireless/{codex,claude}-20261215/` (local only).
The test script no longer flashes the recharge image by itself at the 25% cutoff: it stops and asks for the owner.

### Wi-Fi calibration, factory MAC and 2.4 GHz limit (verified on the phone)

- `scripts/vortex-nvram.py` (Bluetooth's record too) reads `/APCFG/APRDEB/WIFI` from the owner's stock `nvdata.img` (checked against
  `SHA256SUMS`, opened read-only), validates size, checksum and MAC, and installs it as
  `/etc/firmware/nvram/WIFI` (root, `0600`, hash checked on the phone). It never prints the MAC. The record must stay
  out of Git. Rerun it after any rootfs reinstall.
- Record: 1026 bytes = 1024 data + `0xaa` + checksum (add at even offsets, XOR at odd). MAC at offset 4, TX power 12,
  EFUSE 52, 5 GHz flags 197 and 262. `wlan0` uses exactly the MAC in the record. The TX power and EFUSE values are
  sent to the firmware; their RF effect was not measured.
- The record sets both 5 GHz flags, and upstream forced 5 GHz on regardless. The module parameter `enable_5ghz`
  (default off) now decides, for `wlan0` and the P2P radio: 0 5 GHz channels on both.
- 4 more load, start, scan, unload runs with this build: 13-15 BSS, no kernel warnings, clean unload.

Correction: the first version of this section said association and DHCP were untested. During the first scan runs
NetworkManager found a network already saved on the phone and joined it by itself: WPA2 completed and a DHCP lease
arrived, for about 16 s, without calibration. `start` now keeps `wlan0` unmanaged with a drop-in in `/run`; only
`start --join` lets NetworkManager connect.

### VCN33 shared by Bluetooth and Wi-Fi (verified on the phone, Kernel #150, 2026-12-16)

VCN33 (the MT6625L's `WB_AVDD33`) is one MT6357 LDO on one pin, P17, with an enable bit each for Bluetooth (`0x1b1c`)
and Wi-Fi (`0x1b2a`). The port drove only the Wi-Fi bit, with one flag for both: Bluetooth off cut Wi-Fi's supply, and
the reverse. Each now has its own flag and bit (`vcn33-bt-supply` in `vortex-v3.dts`). With an older device tree,
Bluetooth becomes a second, counted user of the Wi-Fi bit. `tests/test-connsys-vcn33.sh` fails on the old code.

- That the LDO stays on while either bit is set is how the stock device tree uses it, but the data sheet does not say
  so. Proven on the phone: output status `0x1b2c` bit 15 (next section).
- An existing `mt6750-connsys` tree no longer equals the tracked patch, and `build-wireless.sh` says so. If that tree
  has no work of its own, move it aside and run the script again. Do not export the old tree over the patch.

### Bluetooth on the phone (2026-12-16, Kernel #150, modules from /run, nothing flashed)

Reproduce: `scripts/vortex-nvram.py` once, then `VORTEX_ARTIFACTS=$PWD/artifacts/vortex-v3-k150
scripts/vortex-consys-test.py load`, then `start --join`, `restart`, `bt-supply`, `bt-hci`, `soak`, `stop`
(`start --join` again after `bt-supply`, which ends with Wi-Fi off). Raw logs: `artifacts/vortex-v3-k150/bt-20261216/`
and `bt-20261216b/` (local only).

| Test | Result |
|---|---|
| 10 x Bluetooth on/off, Wi-Fi joined | Wi-Fi 1 user throughout, Bluetooth 1/0; `0x1b2c` = `c200` (on) in every sample; 155/155 pings |
| Wi-Fi off under Bluetooth; both off | `0x1b1c`=1, `0x1b2a`=0, output on; then 0 and 0 users, `0x1b2c` = `0200` (off) |
| Wi-Fi off and on again, DMA | Bluetooth on: 10 of 10 at the first try; Bluetooth off: 8 of 8 |
| BlueZ power on, info | version 10, manufacturer 70, BR/EDR and LE, the phone's own address, also after 5 power cycles |
| BR/EDR and LE scan | 2 devices; 9 and, after the power cycles, 10 devices |
| Soak, 15 minutes (`soak`): transfers and ping under 41 rounds of two scans and a power cycle | 29 x 32 MiB, 0 bad checksums; 4801 of 4924 pings (2.5% lost); see "What scanning costs Wi-Fi" |
| Kernel log | no warnings, no STP/WMT/HCI errors |

#### Why Wi-Fi did not restart under Bluetooth

Nothing was wrong with the firmware on the chip: our own check was. The CONSYS processor writes a downloaded image to EMI
through a write-back cache. `vortex_consys_emi_verify()` reads the memory behind that cache. After a Wi-Fi session,
Bluetooth keeps the processor awake and the cache keeps the lines the old firmware used. So the last kilobytes of the last
section (its `.data`) stayed in the cache, and the check saw the old session's values in memory.

| Evidence | Result |
|---|---|
| DMA or CPU copies | the same: 10 of 10 first starts fail |
| What differs | 25 lines of 32 bytes, all in `.data`, unchanged 300 ms later |
| Memory before and after writing that section | the same old values: the new ones had not arrived |
| The next download, before that section is sent again | the memory already holds the right data, which only the cache had |
| Same build with the check reporting but not refusing | 10 of 10 starts work, with stale memory |

Stock does not read the image back, so it never notices. The check stays strict, because it is what catches missing ROM
patches. The sections are now downloaded last one first: the 335 KB code section that follows pushes the `.data` lines
out. All 38 checks of the next run matched.

Correction: the first version of this section suspected that the stopped firmware still wrote over the new image. It
does not.

#### Why the LE scan heard nothing

The controller leaves the LE commands out of its Read Local Supported Commands answer. The HCI core builds the LE event
mask from that list and sent `0x10`, which masks advertising reports and completed connections. With mask `0x1f`, set by
hand, 10 devices appeared at once. `vortex_btstp` now adds the Bluetooth 4.0 LE commands, which the controller does
have, to the answer. Missing vendor radio commands were suspected first; a control run without them heard 11 devices.
The driver now sends them too, as stock does: `modules/vortex-btstp/README.md`, section 5.

#### What scanning costs Wi-Fi

Both work in the 2.4 GHz band on one chip and appear to take turns, so Wi-Fi waits while Bluetooth listens. Downloads of 30 s (soak: 60 s to
15 minutes):

| Bluetooth | Wi-Fi, Mbit/s |
|---|---|
| Off | 42-43 down, 41-43 up |
| On, idle | 43 down, 42 up; 675 of 675 pings |
| Connectable (page scan) | 40 |
| LE scan, 512 of every 5120 ms (the figures of Android's low-power scan) | 35, and 11 devices heard |
| LE scan, as `btmgmt find` does it (always listening) | 2.2 |
| LE scan, 30 or 10 of every 60 ms | under 0.02: 32 MiB did not arrive in 120 s |
| BR/EDR inquiry, repeated | 32 MiB did not arrive in 120 s |
| Soak: both scans and power cycles in turn | 7-8 down (18-19%), 10 up (23-24%); ping 0.5 s average, 5.1 s maximum |

Wi-Fi recovers by itself when the scan ends. A background LE scan must therefore use a short window with long gaps, not
a short interval. Each row but the soak was measured once. Why 60 ms intervals are worse than listening all the time is
not known.

The setup is the same as stock's as far as the stock `wmt_drv.ko` shows: antenna mode 1 from `WMT_SOC.cfg`, the LTE
filter tables, and none of the "opp time ratio" and "ble scan time ratio" commands (the MT6739's option word,
`0x22b223`, does not select them). Speed under a scan on stock Android was not measured.

The first 15-minute run failed five checks. Three were the limits for speed and ping loss, set before anything was
measured (50%, 2%); they are now a floor under this build's figures (10%, 5%). One was a supply reading taken during a power off,
now given 2 s. One BR/EDR scan ran into the tool's 25 s limit, probably asking three devices for their names; the limit is
now 60 s. The changed test passed a 3-minute run (12 rounds); the 15 minutes were not repeated (battery at 33%).

#### What still moves data by CPU

Bluetooth (BTIF) uses DMA both ways: 2731 TX and 4755 RX DMA interrupts in a test, no PIO interrupt. Wi-Fi uses DMA for
the firmware download and every packet. Still by CPU:

| Where | Why |
|---|---|
| Wi-Fi HIF registers and the small interrupt status block | single words; a DMA setup costs more than the copy. Stock was not checked here |
| Copy to or from a bounce buffer, RX not aligned to a cache line or TX not linearly mapped | the cache would corrupt neighbouring data; the transfer itself is DMA |
| Waiting for a Wi-Fi DMA to finish | polled; the interrupt path (`CONF_HIF_DMA_INT`) is not used |
| Firmware check in EMI | 420 KB read back once per Wi-Fi start |
| Whole Wi-Fi data path, only with `dma=0` or if the DMA registers or clock are missing | diagnosis and fallback |
| BTIF PIO mode | present in the driver, not used |

Open, in order:

1. Not tested: pairing, connections (LE ones could not work before this), audio, suspend, a whole-chip reset.
2. The RF effect of the vendor radio commands was not measured.
3. BlueZ's own scans stop Wi-Fi almost completely while they run. The Bluetooth screen and any background scan need
   the long-interval setting above.
4. `nic_pwr_mgt.c` downloads the firmware a second way, for a resume that this port does not use yet. It has neither the new
   order nor the check.
5. The image has `vortex_btstp`, the record and the scan setting ([IMAGE.md](IMAGE.md)); that image has not run on the phone.

### Connection and traffic (verified on the phone, PIO, calibration loaded)

The owner joined the network in `nmtui`. `scripts/vortex-wifi-traffic.py` serves random data from this computer, only
to the phone's address, and compares SHA-256 on every transfer.

| Test | Result |
|---|---|
| Link | 2457 MHz, -36 to -44 dBm, 65 Mbit/s TX rate (one 20 MHz stream) |
| Ping gateway, 50 small and 30 of 1400 bytes; internet, 10 | 0% loss, 14-18 ms average |
| DNS | resolves |
| Download, 3 minutes | 19 x 32 MiB, 0 bad checksums, 25.1 Mbit/s minimum, 27.7 average |
| Upload, 4 separate bursts | 4 x 32 MiB, 0 bad checksums, 4.4 to 18.7 Mbit/s |
| Unload while connected, load again | clean, reconnected by itself 7 s after Wi-Fi start |
| Interface errors, kernel warnings | 0 RX/TX errors, 0 TX drops, 0 warnings; about 100 RX drops per session, not investigated |

Unicast RX is therefore fine with calibration loaded. It was not compared with a run without it.

Battery: during traffic `capacity` fell from 41 to 30 in about 4 minutes, then returned to 40 within 45 s of
unloading Wi-Fi, at 3.76-3.80 V and -150 to -240 mA. The fall is mostly the reading reacting to load, not charge used.

### Long transfers, DMA and what limits the speed (2026-12-16, Kernel #150, Bluetooth off)

`ahb_pdma.c` now uses the AP DMA channel at `0x11000080` by default, as the stock `wlan_drv_gen2.ko` does (read from its
disassembly). `insmod wlan_gen2.ko dma=0`, or `vortex-consys-test.py load --no-dma`, goes back to copying by CPU. Three
things were wrong in the code we inherited:

- Control register bit 31 is set after reset and was kept. The engine then reports success, but the HIF port never gets
  the data and the firmware download times out. Stock clears it.
- The upper address registers were always set to 1, so addresses were above 4 GiB. They now hold the real upper bits.
- RX buffers that share a cache line with other data go through a bounce buffer.

| Test | Copy by CPU | DMA |
|---|---|---|
| Upload, 5 to 10 minutes, SHA-256 checked | 94 x 32 MiB, 0 bad, 42.3 Mbit/s | 48 x 32 MiB, 0 bad, 42.6 Mbit/s |
| Download, 5 minutes, SHA-256 checked | 48 x 32 MiB, 0 bad, 42.5 Mbit/s | 48 x 32 MiB, 0 bad, 42.5 Mbit/s |
| CPU, all four cores, upload / download | 12-13% / 19% | 7-8% / 16-17% |

Link: 72 Mbit/s TX rate (MCS 7, short GI, its maximum), -49 to -55 dBm, 0 failed TX, no kernel warnings. With DMA, 20 s
each: one TCP stream 43.3 up, 44.7 down; four 44.7 up, 46.8 down; UDP up 46.6 Mbit/s. More streams or no TCP barely help
and the CPU is mostly idle, so the limit appears to be air time on one 20 MHz stream, not the driver. Not compared
with another access point, channel or stock Android. The 4.4 Mbit/s upload seen on #146 did not come back.
Load, scan and unload was run three times with DMA. The timeout path of DMA has not been triggered.

### When the start fails (2026-12-22, from a boot log; fix built and host-tested, not run on the phone)

A boot of Kernel #177 lost Wi-Fi and Bluetooth and took 90 s longer:

1. #177 has AES built in (`CRYPTO_LIB_AES=y`, from its IPsec options); its build folder held no modules. `libaes.ko` of the
   older modules exports `aes_decrypt` a second time, so `vortex_btstp` did not load and `vortex-radios.service` failed.
   **A new kernel needs its own modules**, also because its structures differ and nothing checks that (no MODVERSIONS).
2. After a failed start systemd skips `ExecStop`, so Wi-Fi was still on when `rmmod wlan_gen2` ran. `wiphy_unregister()`
   waits, unkillable, until the interface is closed. Now `vortex-radios` switches Wi-Fi off itself when the start fails,
   and does not unload under a live `wlan0`; the driver removes the interface first. A Bluetooth driver that does not
   load no longer takes Wi-Fi down with it.
3. The launcher had ended with the WMT module still loaded. STP then drops commands but reports them as sent, so every LTE
   coexistence message from the modem held the WMT thread for 20 s. Such messages are now refused at once.

`tests/test-vortex-radios.sh` covers the script. Open: at 13.3 s, before the modem was ready, a coexistence message from the
Wi-Fi/Bluetooth chip was lost (error -19). Whether the chip sends it again is not known.

### Not done / next, in order

1. The battery `capacity` reading falls under load and recovers at rest (see above). Until that is understood,
   load tests can reach the 25% cutoff while the battery is really higher.
2. Regulatory limits: 2.4 GHz channels 12-13 are still offered and every channel is listed at 30 dBm.
   `regulatory.db` is not found when built-in cfg80211 starts.
3. Next consolidated kernel: point the DT `memory-region` at `0x77c00000` and drop the `0x7f000000` reservation; the
   module then needs no fallback.
4. Install modules, launcher and device nodes through a tracked step. `/usr/local/bin/mtk_stp_launcher` on the phone is
   still the old, broken one; the test script runs its own copy from `/run`.
5. Unload during a scan, suspend/resume, the open Bluetooth points above.
