# TCL Flip 2 family: every model and firmware version, against our 4058G UPEJ baseline

Every TCL Flip 2 (Gflip6) stock dump available to the project (4058G, 4058R/4058C, 4058E, 4058L, T408DL), compared
with the development phone (4058G, `Gflip6_NA_OM`, stock UPEJ: `stock/`, `dump/`). Companion design:
[frankenstein.md](frankenstein.md). Machine-readable: [flip2-matrix.json](flip2-matrix.json).

This document holds no stock binary, no image, no IMEI, serial, MAC, eMMC CID, key or customer value. Per-device
partitions (nvram, proinfo, persist, oempersist, efuse, protect*) were not copied; one proinfo was read for its field
layout only (one 5-character model prefix is recorded; see §8).

Labels: **[E]** evidence read from a file (path given) · **[I]** inference, not proven · **[K]** background knowledge,
not from the dumps, check before relying on it · **[open]** not read.

Dump paths are relative to the dump collection's `Stock ROM Dumps/` directory. Short ids used below:

| id | path | id | path |
|---|---|---|---|
| G-UP2H | `4058G/UP2H/MT6739_TCL_gflip6naom_…` | E-QK5Q / QK6R / QK6V | `4058E/Stock ROM dumps/<ver>/MT6739_TCL_gflip6can_…` |
| G-UPA1 | `4058G/UPA1/…` | L1-PJE6 / PJEE / PJEP | `4058L1/Stock Dumps/<ver> STOCK/MT6739_TCL_gflip6uscc_…` |
| G-UPBI-E1 | `4058G/UPBI-E1/…` (build says UPE1) | R-top | `4058R/FULL BACKUPS FOR EACH SW VERSION/MT6739_TCL_gflip6att_…` |
| G-UPBO | `4058G/UPBO/…` | R-NH6X | `4058R/FULL BACKUPS FOR EACH SW VERSION/NH6X/…` |
| G-UPE6, G-UPE6nb | `4058G/UPE6/…`, `4058G/UPE6/new batch/…` | R-NH6X-2a/2b | `…/NH6X/second try/…` (no scatter, no info, short super) |
| G-UPEJ | `4058G/UPEJ/…` | R-mod | a 4058R set with a patched lk (modified, not stock) |
| G-readback | `4058G readback/…` (build UPBO) | TF-KEE7, TF-KEEZ | `T408DL/Stock ROM dumps/KEE7/…`, `…/KEEZ/…` |
| G-UPCI | `4058G UPCI FULL ROM DUMP/` (raw `*.bin` full-disk set) | TF-KEEZu / KEFHu / KEFSu | `T408DL/Stock ROM dumps/KEEZ (updated from KEE7)/…` etc. |
| C-top, C-NH62, C-NH7A | `4058C/MT6739_TCL_gflip6att_…`, `4058C/NH62/…`, `4058C/NH7A/…` | | |

## 1. Coverage

| Source | State |
|---|---|
| File listing (names and sizes) of every Flip 2 folder (1189 entries) | complete |
| `_Android_info.txt` of all 26 dumps with one | complete |
| `device.txt` of every dump that has it (CM2 dump of **system, vendor, odm, product, system_ext build.prop, recovery fstab**, CPU/DRAM ids), with the `cid=`/`uid=` lines and the partition-address section removed | complete for 25 dumps (R-NH6X-2a/2b have none) |
| LP (dynamic partition) table of G-UPEJ's `super.img` and the sha256 of its system/vendor/product | **identical to our `stock/system/system.img` and `stock/vendor/vendor.img`** (sha256 `78c3dde1…`, `669a28ce…`) |
| One complete non-4058G dump: `4058C/MT6739_TCL_gflip6att_…` (4058R firmware NH6B on a 4058C unit) | boot, recovery, dtbo, lk, preloader, md1rom, md1dsp, spmfw, mcupmfw, loader_ext, logo, scatter compared byte for byte below |
| super.img of every family (system, vendor, product build.props, file manifests, carrier tables) | read: §10 and §11 |
| boot/dtbo/lk/preloader/modem of 4058E, 4058L, T408DL and other 4058G/4058R versions | sizes only (§6), plus the lk version strings of 4058L1 PJEP and T408DL KEE7/KEEZ/KEFH/KEFS (bootloader prefixes `PJ`, `KE`) |
| OTA packages (updater-script, transfer lists) | **[open]** |

So the matrix is complete for **identity, build properties, version history and partition sizes** of every dump, and
**byte-level for one other model (4058R/C, NH6B)**; super contents of every family are covered by §10 and §11.

## 2. The five products

All are MediaTek MT6739, Android 11 `RP1A.200720.011`, security patch **2021-09-05 on every build up to March 2026**
[E: `ro.build.version.security_patch` in all 25 `device.txt`], 1 GiB DRAM [E: `device.txt` `[dram] size=40000000`
where present], CM2 chip ids `hw_code=0699` on every dump [E].

| Product (model) | Device / board / build product | Public name | Carrier target | Versions | MTK release tag | Default region/locale |
|---|---|---|---|---|---|---|
| **4058G** | `Gflip6_NA_OM` / gflip6 / `gflip6naom` | TCL FLIP 2 | US open market; TracFone family (`ro.build.tf_modelnumber=T408DL`) | UP2H (2022-08), UPA1 (2022-10), UPBO (2023-07, 2 dumps), UPE1 (folder "UPBI-E1", 2025-03), UPE6 (2025-07, 2 dumps), **UPEJ (2026-03-13)**, UPCI (raw set, folder name only) | `…bsp_P6`→`P7`→`P10` | US, en-US (locale prop dropped from UPE1 on) |
| **4058R** | `Gflip6_ATT` / gflip6 / `gflip6att` | TCL CLASSIC | AT&T (ringtones `ATT_*`, `ro.com.android.dataroaming=false`, `persist.vendor.disab2G=1`) | NH62 (2022-04), NH6B (2022-06, 3 dumps), NH6X (2023-04), NH7A (2023-05) | `…bsp_P3` on all | US, en-US |
| **4058C** | runs the **4058R firmware** (`gflip6att`) | — | Cricket [K] | (same NH62/NH6B/NH7A builds, in folder `4058C/`) | `P3` | US |
| **4058E** | `Gflip6_CAN` / gflip6 / `gflip6can` | TCL Flip | Canada (`ro.product.locale=en-CA`, region CA, `ro.product.ui_style=Alcatel`) | QK5Q (2023-08), QK6R (2024-12), QK6V (2025-04) | `P6`→`P10` | CA, en-CA, no `ro.boot.wificountrycode` |
| **4058L** (folder 4058L1) | `Gflip6_USCC` / gflip6 / `gflip6uscc` | TCL FLIP Plus | US Cellular (`ro.operator.name=USCC`, the only build that changes it) | PJE6 (2024-04), PJEE (2025-04), PJEP (2026-03-30) | `P10` | US, en-US |
| **T408DL** | `Gflip6_TF` / gflip6 / `gflip6tf` | TCL FLIP 2 | TracFone/Straight Talk/Total (TF) [K]; `ro.com.android.prov_mobiledata=true` | KEE7 (2022-03), KEEZ (2022-06, 2 dumps), KEFH (2023-03), KEFS (2023-12) | `P1`→`P10` (KEFS) | US, en-US |

Evidence: `ro.product.{vendor,odm,product,system,system_ext}.{device,model,name}`, `ro.build.product`,
`ro.product.publicname`, `ro.product.build.date`, `ro.vendor.mediatek.version.release`, `ro.operator.name`,
`ro.product.locale*` in each dump's `device.txt` [E]. Note `ro.operator.name=TF` is also set on the 4058R and 4058E
builds [E]: it is a TCL default, **not** a carrier signal.

**4058C = 4058R firmware.** All three `4058C/` dumps carry `TCL/4058R/Gflip6_ATT` fingerprints [E: `_Android_info.txt`],
while the unit's proinfo SKU field starts with `4058C` [E: local `4058C/…/proinfo.img`, offset 0xa6, 5 bytes; layout
in §8]. TCL ships one ATT-family firmware for both SKUs and the 4058R/ATT lk passes the SKU to Android as
`androidboot.curef=` / `androidboot.cucode=Alcatel_%s` / `androidboot.opset=` [E: strings of `4058C/…/lk.bin`];
the 4058G lk has no such strings [E: `stock/lk.img`].

**4058G SKUs** (from a reseller's notes, not verified here) [K]:
`4058G-2AOFUS1` (UP2H, modem P17 → OTA UPE6 P61), `4058G-2AWFUS1` (UPBO, P48), `4058G-2A9CUS1` (UPA1, P35 → UPE6 P61;
this is also our unit's SKU per `docs/audit/H-partitions.md`). The same notes state that boot/modem/tee/lk in the two
UP2H→UPE6 and UPA1→UPE6 OTAs are byte-identical and only super differs.

## 3. Version history (all dumps)

From `device.txt` / `_Android_info.txt` [E] and the listing sizes [E]. "md1rom" = trimmed readback size of the
modem image (CM2 trims trailing zeros, so sizes compare like-for-like between dumps of the same tool).

| id | incremental | build date (CST) | MTK `_P` | md1rom bytes | lk bytes | preloader | dtbo | notes |
|---|---|---|---|---|---|---|---|---|
| TF-KEE7 | KEE7 | 2022-03-15 | P1 | 23360320 | 678976 | 121784 | 188832 | **non-empty `vendor_boot` (131056)**, `tz` 633760, `logo` 316176, vbmeta* ~131 KiB: a different boot-chain generation |
| C-NH62 | NH62 | 2022-04-12 | P3 | 23357376 | 679888 | 121788 | 57792 | no `ro.vendor.battery.dischargeVol` |
| TF-KEEZ | KEEZ | 2022-06-13 | P1 | 23360320 | 683536 | 122160 | 57952 | |
| TF-KEEZu | KEEZ | 2022-06-13 | P1 | 23360320 | 678976 | 122160 | 188832 | system = KEEZ but lk/dtbo/tz/logo/vbmeta/vendor_boot sizes = **KEE7's**: after OTA the boot chain did not match the system version [I] |
| C-top, R-top, R-mod | NH6B | 2022-06-27 | P3 | 23357376 (R-mod: 23455680) | 679888 | 121788 | 57792 | R-mod: vbmeta* ~131 KiB, oembin 30736, md1rom = NH6X/NH7A size: not a stock set |
| G-UP2H | UP2H | 2022-08-25 | P6 | 23458624 | 683072 | 122372 | 57952 | |
| G-UPA1 | UPA1 | 2022-10-21 | P7 | 23393088 | 683072 | 122372 | 57952 | |
| TF-KEFHu | KEFH | 2023-03-07 | P1 | 23360320 | 683536 | 122160 | 57952 | |
| R-NH6X (+2a/2b) | NH6X | 2023-04-13 | P3 | 23455680 | 679888 | 124080 | 57792 | super shorter than 2 GiB in all three: incomplete readbacks |
| C-NH7A | NH7A | 2023-05-09 | P3 | 23455680 | 679888 | 122024 | 57792 | |
| G-UPBO, G-readback | UPBO | 2023-07-26 | P7 | 23458624 | 683072 | 122372 | 57952 | |
| E-QK5Q | QK5Q | 2023-08-28 | P6 | 23449472 | 683280 | 122352 | 57952 | |
| TF-KEFSu | KEFS | 2023-12-27 | **P10** | 23491392 | 683536 | 122160 | 57952 | kernel of this build runs on our 4058G (§5) |
| L1-PJE6 | PJE6 | 2024-04-15 | P10 | 23458624 | 683328 | 122556 | 57952 | cache 327 KiB (others 100 KiB) |
| E-QK6R | QK6R | 2024-12-10 | P10 | 23482240 | 683280 | 122352 | 57952 | |
| G-UPBI-E1 | UPE1 | 2025-03-27 | P10 | 23524160 | 683072 | 122372 | 57952 | |
| L1-PJEE | PJEE | 2025-04-09 | P10 | 23458624 | 683328 | 122556 | 57952 | |
| E-QK6V | QK6V | 2025-04-15 | P10 | 23482240 | 683280 | 122352 | 57952 | |
| G-UPE6, G-UPE6nb | UPE6 | 2025-07-04 | P10 | 23524160 | 683072 | 122372 | 57952 | |
| **G-UPEJ (baseline)** | UPEJ | 2026-03-13 | P10 | 23556928 | 683072 | 122372 | 57952 | our `stock/` |
| L1-PJEP | PJEP | 2026-03-30 | P10 | 23458624 | 683328 | 122556 | 57952 | newest build available |

Constant on every stock dump [E: listing]: `md1dsp` 6885872, `spmfw` 28560, `mcupmfw` 7232, `swversion` 20576,
`boot`/`recovery` 25165808 (24 MiB partitions), super 2 GiB raw. Sizes equal ≠ bytes equal; see §6 for what is
byte-proven.

Modem patch levels known: NH6B **P14** (md1dsp P15) [E: `4058C/…/md1rom.img`, `md1dsp.img` strings]; UPEJ **P62**
[E: `dump/md1img.img`]; UP2H P17, UPA1 P35, UPBO P48, UPE6 P61 [K: a reseller's notes]. Every modem is the same project
`TK_MD_L4_MDBIN_PCB01_MT6739_S00` / `MOLY.LR12A.R3.MP.V179.5` / flavour `LWCTG_R3_6739` [E: both modems].

## 4. Build-property differences against UPEJ

Differences of the newest build of each
model against UPEJ, after removing version/date/fingerprint noise [E]:

| Property | 4058G UPEJ | 4058R/C NH7A | 4058E QK6V | 4058L PJEP | T408DL KEFS | Class |
|---|---|---|---|---|---|---|
| product device/model/name, `ro.build.product`, publicname | Gflip6_NA_OM / 4058G | Gflip6_ATT / 4058R | Gflip6_CAN / 4058E | Gflip6_USCC / 4058L | Gflip6_TF / T408DL | **model-specific** (identity) |
| `ro.vendor.mediatek.version.release` | `_P10` | `_P3` | `_P10` | `_P10` | `_P10` | version |
| `ro.operator.name` | TF | TF | TF | **USCC** | TF | model-specific (cosmetic) |
| `ro.product.locale` / `.region`, `ro.boot.wificountrycode` | –/US/US | en-US/US/US | **en-CA/CA/–** | en-US/US/– | en-US/US/US | model-specific (region) |
| `ro.product.ui_style` | TCL | TCL | **Alcatel** | TCL | TCL | model-specific (cosmetic) |
| `ro.build.tf_modelnumber` | T408DL | – | – | – | T408DL | TF-family marker |
| `ro.vendor.tct.cdma.less.device` | true | – | – | – | true | model-specific (radio UI) |
| `persist.vendor.disab2G` | 3 | **1** | 3 | 3 | – | model-specific (2G toggle policy) |
| `ro.com.android.dataroaming` | true | **false** | **false** | true | true | carrier default |
| `ro.com.android.prov_mobiledata` | false | false | false | false | **true** | carrier default |
| `ro.config.ringtone` / `notification_sound` / `alarm_alert` | Fresh / Success / Ahead | **ATT_Firefly_default.mp3 / ATT_MOBILITY_BNS_TEXT_IN / ATT_RollingAwake** | = UPEJ | = UPEJ | = UPEJ | carrier branding |
| `ro.default_ring_vibrate` | true | – | false | false | – | cosmetic |
| `ro.usa_child_rule`, `ro.telephony.display_prefer_network`, `ro.default_show_hd_icon` | set | – | – | partly | – | later TCL builds only |
| `ro.lmk.tct_swap*`, `persist.sys.perf.memory.*`, `ro.config.vc_call_vol_default`, `ro.email.open_videotron` | set | – | set | set | – | TCL build generation |
| `ro.vendor.tct.custom.testsim.sbpid=0`, `ro.vendor.mtk_modem_monitor_support=1`, `ro.vendor.have_aeev_feature=1` | set | – | set | set | – | build generation (modem test-SIM SBP hook, see §7) |
| `ro.vendor.mtk_log_hide_gps` | 0 | 1 | 0 | 0 | 1 | debug |

**Identical on every one of the 25 dumps** [E]: `ro.vendor.mtk_md_sbp_custom_value=0`,
`persist.vendor.mtk_usp_switch_mode=1`, `persist.vendor.radio.mtk_dsbp_support=2`,
`ro.vendor.mtk_protocol1_rat_config=Lf/Lt/W/G`, `ro.vendor.mtk_ps1_rat=Lf/Lt/W/G`,
`ro.telephony.default_network=9,9,9,9`, `ro.vendor.mtk_md1_support=9`, `ro.vendor.tct.svn=01001`,
`ro.sf.lcd_density=160`, IMS/ViLTE/WFC persist flags, `ro.vndk.version=30`, `ro.zygote=zygote32`, and the
recovery fstab (`/dev/block` lines byte-identical in all 25). **No build pins an operator (SBP)**: the carrier is chosen at runtime on every model (USP/CXP, our
`flip-carrier-pack` lever) [I from the identical props; the per-unit factory `CXP_SBP` lives in nvdata and was not read].

## 5. Kernel, device tree, panels, keypad, camera, charger (byte-level: 4058R NH6B vs ours)

Our running kernel is **not** a 4058G kernel: `stock/boot.img` (dumped from our phone) is a Magisk-patched
**T408DL KEFS** boot image (header name `BKEFS1S0CT00`, AVB property
`com.android.build.boot.fingerprint=TCL/T408DL/Gflip6_TF:11/…/KEFS`, ramdisk contains `overlay.d/sbin/magisk.xz`),
while `stock/recovery.img` is 4058G UPEJ (`RUPEJ1J0CT00`) [E: `stock/unpack/boot.txt`, `recovery.txt`, AVB footers].
So a T408DL kernel + dtb has already run Debian on a 4058G for the whole project [E: README "verified on the phone"].

| Item | KEFS boot (= running) | UPEJ recovery | 4058R NH6B boot | Result |
|---|---|---|---|---|
| Kernel | `4.14.186-gf745a32-dirty`, built 2023-12-27 | (same dtb as KEFS) | `4.14.186-g7df66a5-dirty`, built 2022-06-27 | same base, newer build |
| Kernel config (IKCONFIG) | == `stock/config-stock` | | 5237 lines | NH6B lacks only `gc9307p_2nd_qvga_spi_cmd` in `CONFIG_CUSTOM_KERNEL_LCM`, `CONFIG_CUSTOM_KERNEL_BAROMETER`, `CONFIG_MTK_SPL07` [E] |
| Base dtb (in boot.img) | sha256 `23d743bf…` | **identical** to KEFS | `cdc75b08…` | only diff: NH6B lacks `arm,no-tick-in-suspend` in the timer node [E: dtc diff] |
| dtbo (1 entry, id 0, no board-id table) | == UPEJ `recovery_dtbo` == `stock/dtbo.img` | | 53933-byte overlay | only diff: NH6B lacks `spl07@77` (barometer) under the sensor I2C fragment [E]; `stock/live.dts` has both diffs present |
| Main LCD drivers | `gc9307p_qvga_spi` (GC9307P COE 240×320), `gc9307p_2nd_qvga_spi`, `st7789v_qvga_spi` (ST7789V3A TDT) | | same minus `gc9307p_2nd` | panels are **probed** (`lcm_spi_panel_probe`); a unit with the second-source GC9307P needs the newer kernel [I] |
| Outer LCD | GC9104P COE 128×128, ST7735S TDT, ST7735S TXD | | same | probed |
| Keypad | `sn7326,matrix-keypad` + `mtk-kpd` | | same | identical driver set |
| Cameras | `gc02m1_mipi_raw` (GC02M1 CXT 2M), `gc5035_mipi_raw` (GC5035 Shinetech 5M) | | same | second source, probed |
| Charger | `bq24158`/`bq2415x` | | same | |
| Boot ramdisk `fstab.mt6739` | | | identical | |

Kernel compatible-string sets differ only by `mediatek,barometer`, `mediatek,lps22hh`, `mediatek,SPL07` (KEFS
extra) [E: `strings` of both decompressed kernels]. **Conclusion for 4058G vs 4058R/C: one kernel+dtb+dtbo (the
newest, KEFS/UPEJ generation) is a strict superset** [E for these two models; I for 4058E/4058L/other T408DL builds,
whose boot images were not read].

Components on the 4058C unit, compared with our 4058G unit without recording values: camera, main-LCD and battery
records in proinfo are **byte-equal** to ours [E: §8 offsets]. Battery: only `ro.vendor.battery.dischargeVol=3200`
is visible in props (all models but NH62/KEE7); fuel-gauge tables are in vendor/kernel and nvcfg **[open]**.

## 6. Bootloader chain, signing, anti-rollback

| Image | 4058R NH6B vs 4058G UPEJ (bytes) |
|---|---|
| `spmfw`, `mcupmfw`, `logo` | **payload byte-identical**, cert1/cert2 differ [E: MTK image headers, sha256 of payloads] |
| `loader_ext` (DRAM calibration + etc) | payload differs (24900 vs 24904 B) |
| `lk` | different build: `gflip6att-38928b3-20220304182100-20220627142835` vs `gflip6-8535569-20220816183917-20260313141640`; version strings `UNH6B1B0CT00` vs `UUPEJ1J0CT00`; ATT lk adds `androidboot.curef/cucode/opset`; the UPEJ lk knows the `gc9307p_2nd_qvga_spi` panel and its fdt path strings differ (e.g. `/gpio_keys`) [E: strings]. Each lk embeds its own copy of the base dtb (`lk_main_dtb`, 70175 vs 70210 B) |
| preloader | built from `Gflip6_ATT/vNH6B` vs `Gflip6_NA_OM/vUPEJ` trees; same security code (`sbc_en`, `img_auth_required`, `Bypass antirollback`, `IMG_VER`) [E] |
| `md1rom` / `md1dsp` | different patch levels (P14 vs P62) |

**Per-model MTK signing keys.** Every cert1 in the 4058R images carries public keys `7cb62068…`/`e09d5821…`; every
cert1 in the 4058G images carries `b59213f5…`/`847e9e1b…` (lk has a third pair `9af8a28b…`/`952a0d4b…`) [E: sha256 of
the RSA-2048 moduli in cert1/cert2 of spmfw, logo, lk, md1rom, loader_ext]. Same payload, different keys: the
secure-boot root differs per model [E]. Whether a given unit enforces it depends on its eFuses (`sbc_en`), which
were not read. A modified 4058R set with an lk patched to boot (a `flash:`→`hsalf:` string patch, per its notes) implies
at least that unit does not authenticate lk [I, patched image not read].

AVB: KEFS boot footer rollback index **5**, NH6B boot **2**, UPEJ recovery **0**; boot/recovery/vbmeta keys differ
per image (`789fcdcd…`, `c8548e95…`, `519056e8…`); our phone's live cmdline shows `androidboot.antirollback=0,0,0,0,0,1`
and `verifiedbootstate=orange` [E: AVB footers; the phone's live cmdline]. The T408DL KEE7 set carries ~131 KiB vbmeta
images and a populated `vendor_boot`; all later builds use ~3 KiB vbmeta and an empty `vendor_boot` [E: sizes].

## 7. Modem and carrier data

- Same modem project on 4058R and 4058G (§3). UPEJ's modem adds `[EXT_TCL] convert_to_op_sbpid_for_00101 …
  testsim.sbpid` (test-SIM SBP override fed by `ro.vendor.tct.custom.testsim.sbpid`, a property only the 4058G/E/L
  builds set) [E: modem strings, §4].
- The modem reads Android properties `ro.vendor.tct.svn`, `ro.product.model`, `ro.product.manufacturer`,
  `ro.build.version.incremental` (both modems) [E: strings]. **The model name reaches the modem** (IMS/USSD/IMEISV
  paths) [I on exact use].
- 4058G carrier data (baseline, already in our build): USP regional pack `OP07_SPEC0407, OP08, OP12, OP20, OP236`
  (+OP00) [E: `stock/usp/usp/usp-info.txt`]; CarrierExpress map 399 MCC-MNC ranges → operator ids, e.g. AT&T
  `310410…`→07, T-Mobile `310260…`→08, Verizon `311480-311489`→12, Sprint `312530`→20, US Cellular
  `311220-311229, 311580-311589`→236 [E: `stock/cxp/operator_map_list.txt`].
- Per-model operator packs, apns-conf, CarrierConfig, carrier_list, ecc lists, IMS configs of 4058R/E/L/T408DL:
  **[open]** (inside super).
- Cross-flash risk reported by a reseller: flashing older modem firmware onto a unit that had a newer one (P61→P48)
  "breaks incoming SMS" because `/mnt/vendor/nvdata/md/NVRAM/SWCHANGE.TXT` records a downgrade [K; not verified].

## 8. Partition table and proinfo layout

The 4058R/C scatter (`4058C/…/MT6739_Android_scatter.txt`) matches our phone's GPT (`dump/gpt_primary.bin`) for all
45 partitions, offsets and sizes; the only differences are the end-relative `userdata`/`otp`/`flashinfo` placeholders
of the scatter format [E: parsed both]. Scatter sizes [E: listing]: 20138 bytes for every 4058G, 4058C,
4058E and 4058R stock dump, 20139 for 4058L, 20130/20137 for T408DL, 20055 for R-NH6X. A few bytes of difference fit
different file names or a project label, not a different layout [I: those scatters were not read]. Non-A/B, `super` 2 GiB at 0x21000000, `vendor_boot` partition present (64 MiB) but empty except T408DL KEE7.

proinfo layout (from our own unit, `dump/proinfo.img`; values not recorded) [E]:

| Offset | Content |
|---|---|
| 0x0c | 29-char upper-case/digit field |
| 0xa3 | 3-char prefix + **CUREF/SKU** (`<model>-<code>`, 16 chars total); model prefix at **0xa6** |
| 0x191 | 32-char lower-hex field |
| 0x20000 + n | component records: 12-char part number, then name at +0x28: **camera** 0x20028, **main LCD** 0x20118, **eMMC vendor** 0x201a8 / part 0x201b8, **battery vendor** 0x203d8 / **battery model** 0x203e8; further records at 0x207d0, 0x20960 |

The 4058C unit's proinfo has the same layout (printable fields at the same offsets) [E].

## 9. Classification against the UPEJ baseline

| Piece | Class | Evidence |
|---|---|---|
| SoC, DRAM size, partition layout, scatter | identical | §2, §8 |
| Kernel, base dtb, dtbo | same-file-different-version; newest is a superset (second-source panel/barometer added later) | §5 [E 4058R; open others] |
| Panels, keypad, cameras, charger drivers | identical set, runtime-probed | §5 |
| spmfw / mcupmfw / logo payload | identical payload, **model-specific signature** | §6 |
| lk, preloader, loader_ext, tee | **model-specific** (build tree, keys, cmdline) | §6 |
| md1rom / md1dsp | same project, per-build patch level, **model-specific signature**; must stay the unit's own | §3, §6, §7 |
| Product identity props | model-specific | §4 |
| Region/locale, 2G policy, roaming/provisioning defaults, ringtones | carrier/region-specific, data-driven from the model | §4 |
| SBP / operator selection | carrier-specific, runtime (CXP_SBP) on every model | §4, §7 |
| Vendor blobs, HALs, audio/camera/battery params, carrier XMLs of non-4058G models | **per family**, read from each newest super: RIL, IMS, TEE trustlets, audio/camera tuning differ; modules/firmware pair with our kernel; carrier tables equal or subsets (ECC: 4058L adds U.S. Cellular) | `tools/platform/multi-model/README.md` |

## 10. Corrections from complete supers

The build.prop files inside four complete stock supers (4058R NH62, NH6B, NH7A from the `4058C/` dumps; 4058E QK5Q)
and our UPEJ dump were read with `tools/lpsuper.py` (LP metadata) and debugfs. Details and tests: `tools/platform/multi-model/`.

| Claim above | Correction | Evidence |
|---|---|---|
| `device.txt` holds each dump's build.prop | Its **vendor** section equals the super's vendor build.prop (0 differing keys on 5 of 5 builds). Its **product** section does not: `ro.vendor.tct.svn`, `ro.def.ota.ver`, `ro.vendor.tct.ver.product`, `def.ecc.apn.type` differ on all 5 (and `ro.product.ui_style`, `ro.email.open_videotron` on QK5Q) | [E] super build.prop vs `device.txt`, 5 builds |
| `ro.vendor.tct.svn=01001` identical on all dumps (§4) | Per build: NH62/NH6B `01002`, NH7A `01003`, UPEJ `01006`, QK5Q `01007` (product build.prop). `01001` is the device.txt value only. The modem reads this property | [E] product build.prop; modem strings (§7) |
| `ro.vendor.mtk_md_sbp_custom_value=0` identical (§4) | The **vendor** build.prop pins `0x07` on 4058R (NH62/NH6B/NH7A) and `0xEC` on 4058L (device.txt vendor section); the **product** build.prop sets `0` on every build and loads last, so the effective stock value is `0` everywhere. The conclusion "no build pins an SBP" holds for the effective value only | [E] vendor + product build.prop |
| 4058E `ro.product.ui_style=Alcatel` (§4) | The QK5Q super's product build.prop says `TCL`; `Alcatel` is the device.txt value | [E] QK5Q product build.prop |
| QK→4058E lk prefix [I] (frankenstein §2) | The 4058E QK5Q lk carries `UQK5Q1Q0CT00`; its proinfo SKU prefix is `4058E` | [E] QK5Q `lk.bin` strings; 5 bytes at proinfo 0xa6 |
| Carrier data of other models [open] (§7) | 4058R (NH62/NH6B/NH7A) and 4058E (QK5Q) carry the **same** USP packs (OP00/07/08/12/20/236), ECC lists, SPN tables, `plmn-list.conf` and `cdma_call_conf.xml` as UPEJ (sha256 equal). CarrierExpress `operator_map_list`: UPEJ = QK5Q (399 rows); 4058R has 397 (lacks 311660, 311882 → OP08). CarrierConfig: UPEJ has every 4058R/4058E file; 4 shared files differ in keys (§ README 4 of multi-model). `apns-conf.xml` differs per build; the only network a newer model build has and UPEJ's stock database lacks is 708-02 (4058R NH7A) | [E] `carrier-manifest.py` on 5 supers |

## 11. Every family read from its own super

The newest super of each model (4058R NH7A, 4058E QK6V, 4058L PJEP, T408DL KEFS) was read against UPEJ: file manifests of vendor/system/product, the build.prop files, the carrier
tables and FPMessaging. Results and what the image does with them: `tools/platform/multi-model/README.md`. Corrections
to the claims above: 4058L's firmware reports `ro.product.model=4058L1` (§4 said
4058L, from device.txt); `ro.vendor.tct.svn` is 01001 (4058L PJEP), 01006 (T408DL KEFS), 01011 (4058E QK6V).
All 19 complete builds are read (each older one as its delta over its family's newest; the T408DL KEE7 dump has a damaged system build.prop, its vendor and product are intact). Still not read: boot/dtbo/lk of 4058E/4058L beyond the lk version strings.

