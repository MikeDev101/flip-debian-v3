# Does one kernel and device tree cover every model?

Read-only and offline, from the stock dumps: the kernel, device tree and dtbo of every model against what we boot
(4058R/4058C and 4058E in §0-7, 4058L and T408DL in §9), for [frankenstein.md](frankenstein.md) §3 row "Kernel + dtb +
dtbo". Machine-readable: [kernel-coverage.json](kernel-coverage.json). Labels: **[E]** evidence read from a file
(path given) · **[I]** inference, not proven · **[open]** not read. Nothing here has run on a model other than the 4058G.

No stock binary, image or identity is in this document. Hashes are sha256 prefixes (12 hex) of extracted parts;
key hashes are sha256 prefixes (8 hex) of public RSA moduli/AVB key blobs, comparable with
[flip2-matrix.md](flip2-matrix.md) §6.

## 0. Answer

**Yes for 4058E and 4058R/4058C, with no kernel, config, driver or dts change.** The kernel we boot (T408DL KEFS,
`4.14.186-gf745a32-dirty`) has every driver any of the six 4058R/E kernels has; the 4058E base dtb and dtbo are
**byte-identical** to ours; the 4058R base dtb and dtbo differ from ours only by one timer flag and one barometer
node, neither of which is model hardware we use. Our boot image needs no per-model dtbo, no per-model dtb and no
selection by `flip-model` or lk. What stands between our image and those phones is **not the kernel** but: an
unlocked bootloader on each unit ([open] how), and on-phone acceptance (§7). Evidence level: static images only.

| Model (dumps) | Kernel (ours covers it?) | Base dtb vs ours | dtbo vs ours | Keymap vs GUI | Verdict |
|---|---|---|---|---|---|
| 4058E QK5Q, QK6R, QK6V | yes: config ⊆ ours, driver strings ⊆ ours [E] | **identical** (same sha) [E] | **identical entry** [E] | identical [E] | one image fits [E static, I runtime] |
| 4058R/4058C NH7A | yes [E] | **identical** [E] | lacks `spl07@77` only [E] | identical [E] | one image fits [E static, I runtime] |
| 4058R/4058C NH62, NH6B | yes [E]; NH62 also has 3 display-ioctl validation functions no later build has (not a driver) | lacks `arm,no-tick-in-suspend` only [E] (not used: our boot image carries its own dtb, §3) | lacks `spl07@77` only [E] | identical [E] | one image fits [E static, I runtime] |

## 1. Sources

Dumps (complete), relative to the dump collection:

| id | path | lk version string | boot header name |
|---|---|---|---|
| NH62 | `4058C/NH62/MT6739_TCL_gflip6att_…/` | `UNH62120CT00`, `gflip6att-38928b3-…-20220412135334` | `BNH62120CT00` |
| NH6B | `4058C/MT6739_TCL_gflip6att_…/` | `UNH6B1B0CT00`, `gflip6att-38928b3-…-20220627142835` | `BNH6B1B0CT00` |
| NH7A | `4058C/NH7A/MT6739_TCL_gflip6att_…/` | `UNH7A1A0CT00`, `gflip6att-db8a6d1-…-20230509111400` | `BNH7A1A0CT00` |
| QK5Q / QK6R / QK6V | `4058E/Stock ROM dumps/<ver>/MT6739_TCL_gflip6can_…/` | `UQK5Q1Q0CT00` / `UQK6R1R0CT00` / `UQK6V1V0CT00`, `gflip6-0f7baf4-…` | `BQK5Q1Q0CT00` / `BQK6R1R0CT00` / `BQK6V1V0CT00` |

Baseline (what we boot): `stock/boot.img` = Magisk-patched **T408DL KEFS** boot (kernel + base dtb used by
`build/mkboot.sh` from `stock/unpack/boot/`), `stock/recovery.img` = 4058G UPEJ (its `recovery_dtbo` is put in our
boot images), `stock/dtbo.img` / `stock/lk.img` = our phone's own UPEJ partitions, `stock/live.dts` = the device
tree the running phone sees, `stock/config-stock` = KEFS IKCONFIG. `kernel-4.14/` (+ `kernel-patches/`) is only
used for out-of-tree modules (`build/kernel-build.sh`); the kernel we boot is the **unmodified KEFS binary** [E:
`build/mkboot.sh` `--kernel "$STOCK/boot/kernel"`]. The tree has no gflip6 dts [E: `kernel-4.14/arch/arm/boot/dts`].

Method: `unpack_bootimg`; gzip payload at zImage offset 17740 → `Image`; `scripts/extract-ikconfig`; boot `dtb`
section and `dtbo.img` are Android DT tables (magic `d7b7ab1e`, 1 entry, id 0) → entries decompiled with
`dtc -s`, merged with `fdtoverlay`; lk parsed by MTK image headers (`lk`, `lk_main_dtb`, `cert1`, `cert2`); AVB
footer/vbmeta parsed by a small reader (scratch only, not committed); kernel driver sets compared as printable
identifier strings present in one `Image` and absent (not even as a tail-merged suffix) from the other.

## 2. Kernel

| Image | `Linux version` | build date | IKCONFIG vs ours (KEFS = `stock/config-stock`) |
|---|---|---|---|
| **KEFS (ours)** | `4.14.186-gf745a32-dirty` | 2023-12-27 | — (5238 lines) |
| UPEJ (`stock/recovery.img`) | `4.14.186-gaf41e69-dirty` | 2026-03-13 | **identical** |
| NH62 | `4.14.186-gff9d5b4-dirty` | 2022-04-12 | lacks `gc9307p_2nd_qvga_spi_cmd` in `CONFIG_CUSTOM_KERNEL_LCM`, `CONFIG_CUSTOM_KERNEL_BAROMETER`, `CONFIG_MTK_SPL07` |
| NH6B | `4.14.186-g7df66a5-dirty` | 2022-06-27 | same three as NH62 |
| NH7A | `4.14.186-g5332211-dirty` | 2023-05-09 | lacks `CONFIG_CUSTOM_KERNEL_BAROMETER`, `CONFIG_MTK_SPL07` |
| QK5Q / QK6R / QK6V | `4.14.186-gfa95ed6-dirty` (one source commit) | 2023-08-28 / 2024-12-10 / 2025-04-15 | lacks `CONFIG_CUSTOM_KERNEL_BAROMETER` (has `CONFIG_MTK_SPL07=y`, which compiles nothing without it) |

All [E]: same compiler (Android clang 11.0.1), same `CONFIG_ARCH_MTK_PROJECT="gflip6"`, same
`CONFIG_BUILD_ARM_APPENDED_DTB_IMAGE_NAMES="gflip6"`, same panel/camera/charger/combo/accdet/keypad options
(`CONFIG_CUSTOM_KERNEL_IMGSENSOR="gc02m1_mipi_raw ov02b10_mipi_raw gc08a3_mipi_raw gc5025a_mipi_raw gc5035_mipi_raw"`,
`CONFIG_MTK_COMBO_CHIP="CONSYS_6739"`, `CONFIG_CHARGER_BQ24158_V1`, `CONFIG_TCT_CHARGER`, `CONFIG_MTK_ACCDET`,
`CONFIG_MTK_ADDITIONAL_BATTERY_TABLE`). **Our config is a superset of every 4058R/E config** [E].

Compiled-in driver set (identifier strings, §1 method) [E]:

| Model | In that kernel, missing from ours | In ours, missing from that kernel |
|---|---|---|
| NH62 | `disp_validate_input_params`, `disp_validate_ioctl_params`, `disp_validate_output_params` (display-ioctl parameter checks; not a driver, gone again from NH6B on) | barometer stack: `mediatek,barometer`, `mediatek,lps22hh`, `mediatek,SPL07`, `icp201xx_*`, `lps22hh_*`, `baro_*`; `gc9307p_2nd_*` panel |
| NH6B | none | same as NH62 |
| NH7A | none | barometer stack only |
| QK5Q, QK6R, QK6V | none | barometer stack only |
| UPEJ | none | none |

Model-identity strings in the kernels: none (`4058*`, `T408*`, `gflip6att`, `Gflip6_*`, `curef`, `opset` absent; only the
common `enable_gflip6_series`) [E]. So the kernels carry no per-model code path [E for the strings; I that no
behaviour hides in code without strings].

Panel drivers [E: kernel strings]: ours has `gc9307p_qvga_spi`, `gc9307p_2nd_qvga_spi`, `st7789v_qvga_spi` (main) and
`st7735s` with `GC9104P`/`ST7735S` sub-panel tables (outer); NH62/NH6B lack only `gc9307p_2nd`. The lk of each
model probes the same set it can drive: NH62/NH6B lk know `gc9307p_qvga_spi`, `st7789v_qvga_spi`; NH7A, QK5Q/6R/6V and
our UPEJ lk also `gc9307p_2nd_qvga_spi` [E: lk strings]. So **no lk of these models can report a main panel our
kernel lacks** [E]. lk passes the probed panel in `atag,videolfb` (our phone: `gc9307p_qvga_spi`) [E: `stock/live.dts`].

Vendor modules: we load the UPEJ vendor `.ko` files (`wmt_drv`, `wmt_chrdev_wifi`, `wlan_drv_gen2`, `bt_drv`,
`gps_drv`, `fmradio_drv`; vermagic `4.14.186-gaf41e69-dirty`) into the KEFS kernel today [E: `build/android-rt`,
`flip-wifi`, `flip-bt`; verified on our phone per README]. Those come from our shipped vendor tree, not the unit, so
they are the same on every model [E]; the 4058R/E vendor modules are never needed [I].

## 3. Device tree

### 3.1 Base dtb (boot.img v2 `dtb` section, entry 0) and lk's own copy (`lk_main_dtb`)

| Source | entry sha | vs ours |
|---|---|---|
| ours: KEFS boot = UPEJ recovery = UPEJ `lk_main_dtb` | `1aab6eade206` (70210 B) | — |
| NH7A boot, NH7A `lk_main_dtb`, QK5Q/QK6R/QK6V boot and `lk_main_dtb` | `1aab6eade206` | **identical** [E] |
| NH62/NH6B boot and `lk_main_dtb` | `27936046c578` (70175 B) | lacks `arm,no-tick-in-suspend` in the arch timer node; nothing else [E: dtc diff] |

Our boot image carries the KEFS dtb (`build/mkboot.sh --dtb`). lk strings `prepare_kernel_dtb`, `can't find v2 dtb`
indicate lk hands the kernel the boot-image dtb [I]; our phone cannot tell the two apart (identical bytes). If an
NH62/NH6B-era lk used its own copy instead, the only effect is the missing timer flag, i.e. what stock NH6B ran
with [I]. Acceptance item §7.4 covers it.

### 3.2 dtbo (partition `dtbo`, 1 entry, id 0, no board-id table; lk applies it, cmdline `androidboot.dtbo_idx=0`)

| Source | entry sha | vs ours |
|---|---|---|
| ours: phone `dtbo` (UPEJ) = UPEJ `recovery_dtbo` (in our boot images) | `16113118be1b` (54091 B) | — |
| QK5Q, QK6R, QK6V `dtbo` and `recovery_dtbo` | `16113118be1b` | **identical** [E] |
| NH62, NH6B, NH7A `dtbo` and `recovery_dtbo` | `cb0c1cd98af6` (53933 B) | lacks `spl07@77` (`mediatek,spl07`, I2C 0x77) and its `__symbols__` entry; phandles renumbered; nothing else [E: dtc diff] |

Each `dtbo` partition also carries an MTK `cert1`/`cert2` trailer signed with the **model's** key (§5) [E], so a
dtbo is never copied between models. None needs to be: the unit's own dtbo is what lk applies, and it is already
right for our kernel [E for content].

### 3.3 Our live tree = base + dtbo + lk runtime nodes

`fdtoverlay` of the KEFS base with our dtbo, compared with `stock/live.dts` by node, property and value: **equal**,
apart from what lk adds at boot: `/chosen` (`bootargs`, `atag,*`, `emi_info,*`, `mrdump,*`, `ccci,modem_info_v2`,
initrd), `/memory` info properties, `reserved-memory/mblock-*`, `/firmware/android`, `/bootprof`, `/md_attr_node`
(`md_product_name_model_id`, `md_drdi_rf_set_idx`), and `/model = "MT6739CH"` [E]. These runtime values come from
each unit's own lk, preloader and DRAM, which our image never replaces. So on a 4058E the kernel sees our exact
static tree; on a 4058R/C it sees it minus `spl07@77` [E static; I runtime].

### 3.4 Model-specific hardware, node by node

Every hardware description lives in the base dtb or dtbo, so §3.1–3.2 settle it: **identical on 4058E**, identical
on 4058R/C except the barometer node [E]. Inventory (all models) [E: decompiled dtbo/base]:

| Area | Nodes / values |
|---|---|
| Main display | `lcd_spi@0` (`mediatek,lcd-spi-display`), id GPIOs for second-source detection; panels §2 |
| Outer display | `mediatek,st7735s` (fbtft, 8-bit SPI, `dc-gpios`, `reset-gpios`, two `id-gpios`); sub-backlight on `awinic,aw2027_led` |
| Keypad | `keypad@58` `sn7326,matrix-keypad` (I2C, reset GPIO, 23-entry `sn7326,keymap-value`); `mediatek,kp` (`kpd-hw-init-map` 114, 212; `kpd-sw-pwrkey` 116; `kpd-sw-rstkey` 115); `gpio-keys` `ClamShell_key` code 252 (lid, wakeup) |
| LEDs | `aw2027@64` (`button-backlight`, `subbacklight`), `mediatek,lcd-backlight`, red/green/blue, keyboard/jogball backlight nodes |
| Charger / gauge | `bq24158@D6` (`mediatek,bq24158`), `sw_charger@6a`, `mediatek,charger`; `mediatek,bat_gm30` with three batteries by ID resistor: `TLi017C1:BYD:1850mAh`, `TLi017C7:Veken:1850mAh`, `TLi017CA:TMO:1850mAh`, profiles T0–T4 |
| Audio | MT6357 codec `mediatek,mt_soc_codec_63xx`, `mediatek,pmic-accdet` (headset; key codes in the KEFS accdet driver, same on all) |
| Cameras | `camera_main`/`_af`/`_eeprom`, `camera_sub`/`_eeprom`; sensors per `CONFIG_CUSTOM_KERNEL_IMGSENSOR` (§2) |
| Sensors | `gsensor@4c`, `msensor@0c`, `gyro@68`, `cap_touch@5d`, `lps22hh@5d`, `cust_barameter@1`, `spl07@77` (ours and 4058E only) |
| Connectivity | `mediatek,mt6739-consys`, `mediatek,wifi`, `mediatek,btif`, `mediatek,gps`, `gpslna@0..2`, `mediatek,nfc` node |
| Other | `mediatek,vibrator`, `mediatek,mtk-usb`, regulators under `mt6357-pmic` (base dtb), SIM/FDD-band GPIOs (dtbo fragment 37) |
| Memory | base dtb `memory` 1 GiB at 0x40000000; DRAM 1 GiB on every dump (`[dram] size=40000000`) [E: each dump's `device.txt`] |

**DTS nodes ours lacks, per model: none** (4058R/C and 4058E have no node or property that our tree lacks) [E].

## 4. Keypad: every model's codes against our GUI

The keymap is data in the dtbo (`sn7326,keymap-value`, `kpd-*`, `gpio-keys`) read by the KEFS drivers we run on
every model; the 4058E dtbo is byte-identical and the 4058R/C dtbo differs only by the barometer node, so **every
model emits the same codes** [E]. Decoded (code = low 12 bits; row/col split = bits 16+ / 12–15 [I]):

| Linux code | Source | GUI constant (`build/gui/flipui.h`) |
|---|---|---|
| 139 `KEY_MENU` | sn7326 r4c1 | `K_SOFT_LEFT` |
| 48 `KEY_B` | sn7326 r3c0 | `K_SOFT_RIGHT` |
| 28 `KEY_ENTER` | sn7326 r5c3 | `K_OK` |
| 158 `KEY_BACK` | sn7326 r4c0 | `K_BACK` |
| 103/108/105/106 | sn7326 r4c3/r1c1/r2c3/r4c2 | `K_UP`/`K_DOWN`/`K_LEFT`/`K_RIGHT` |
| 231 `KEY_SEND` | sn7326 r0c2 | `K_CALL` |
| 30 `KEY_A` | sn7326 r5c1 | `K_MESSAGES` |
| 138 `KEY_HELP` | sn7326 r5c2 | `K_CONTACTS` |
| 2–10 `KEY_1`–`KEY_9`, 11 `KEY_0` | sn7326 (10 entries) | `K_1`…, `K_0` |
| 522 / 523 | sn7326 r2c2 / r2c0 | `K_STAR` / `K_POUND` |
| 114 `KEY_VOLUMEDOWN`, 212 `KEY_CAMERA` | `mediatek,kp` `kpd-hw-init-map` | `K_VOLDOWN`, `K_CAMERA` |
| 116 `KEY_POWER`, 115 `KEY_VOLUMEUP` | `kpd-sw-pwrkey`, `kpd-sw-rstkey` (PMIC) | `K_POWER`, `K_VOLUP` |
| 252 | `gpio-keys` `ClamShell_key` | `K_LID` |
| 164 `KEY_PLAYPAUSE` | accdet driver (KEFS kernel on every model) | `K_HEADSET_HOOK` |

Every `K_*` has its source and every emitted code has a `K_*` [E]. The GUI opens every `/dev/input/event*` and
matches codes, not device names (`build/gui/platform.c` `inputs_open`), so device naming cannot differ either [E].
Not proven: that the **printed key legends** of a 4058E/4058R keypad match these positions (e.g. the keys for
Messages/Contacts) [I: same dtbo makes a different legend unlikely; check on a unit, §7.2].

## 5. Boot chain, signing and footer constraints per model

| | 4058G (ours) | 4058R/C NH62 / NH6B / NH7A | 4058E QK5Q / QK6R / QK6V |
|---|---|---|---|
| MTK cert keys (lk, `lk_main_dtb`, dtbo, logo, md1rom) | `b59213f5`/`847e9e1b` (lk 3rd pair `9af8a28b`/`952a0d4b`) | `7cb62068`/`e09d5821` | **`398f9040`/`8b449558`** (new) [E] |
| boot / recovery images | AVB only, no MTK cert [E] | same [E] | same [E] |
| `vbmeta` chains | boot→`f2b1ab4d` (loc 3), vbmeta_system (loc 2), vbmeta_vendor (loc 4); hash of `dtbo` | boot→`c8548e95` (loc 3), same layout | boot→`4c479747` (loc 3), same layout |
| boot footer (stock) | our KEFS boot: key `789fcdcd`, rollback **5** | rollback 1 / 2 / **3** | rollback **0** |
| recovery footer key, rollback | `519056e8`, 0 | `781558c8`, 1 / 2 / 3 | `31143ad2`, 0 |
| boot/recovery partition | 24 MiB | 24 MiB | 24 MiB (all 45 scatter rows equal to 4058R/C, ignoring the tool line) [E] |
| boot header | v2, page 2048, kernel 0x40008000, ramdisk 0x45000000, tags/dtb 0x44000000, cmdline `bootopt=64S3,32S1,32S1 buildvariant=user` | same [E] | same [E] |

Derived facts:
- **Our 4058G already boots a boot partition whose footer key (`789fcdcd`, KEFS) is not the key its vbmeta chains to
  (`f2b1ab4d`, UPEJ)**, and whose hash no longer matches; it boots `orange` (`androidboot.vbmeta.device_state=unlocked`,
  `verifiedbootstate=orange` in `stock/live.dts` bootargs) [E]. A 4058R/E unit chains boot to its own key, so our
  image fails AVB there in exactly the same way [E for the keys]; an unlocked lk of the same code base continues in
  orange as ours does [I]. The 4058E lk text equals our UPEJ lk apart from version strings; the 4058R lk adds only
  the `curef`/`cucode`/`opset` cmdline and its SKU list [E: lk strings diff]. All three carry `flashing unlock`,
  `boot state: orange`, the AVB rollback/verification messages and `decap_dtbo_from_bootimg` [E].
- So the footer **donor need not be per unit** (frankenstein §3 "Boot-image AVB footer" can drop "use each unit's own
  footer"): no donor makes the signature valid for our image on any model; the only hard requirement is the same
  partition size (24 MiB everywhere) [E sizes; I that lk only needs a parseable footer, as on our phone].
- **CM2 dumps are trimmed by 16 trailing zero bytes** (every 4058R/E `boot.img`/`recovery.img` is 25165808 B, the AVB
  footer sits at end−48). `tools/avb-footer.py` takes the partition size from the donor length and the footer from
  its last 64 bytes; given such a dump it **fails its `AVBf` assertion** (safe). Any per-model donor must be a full
  partition read or padded to the GPT size [E].
- Rollback: our image carries index 5 at location 3, ≥ every 4058R/E stock value, so a rollback check can never
  refuse it [E values]. Whether an unlocked lk **raises** the stored index after booting it (which would block a
  later relocked stock boot) is not known [I: lk has `[avb] bypass update avb otp ver`; not traced].
- Never write `lk`, `dtbo`, `logo`, `vbmeta*`, `md1*` across models: all are signed with the per-model MTK key or
  hashed by the model's vbmeta [E]. Our install writes none of them, and nothing here requires it.
- `mkboot.sh --board RUPEJ1J0CT00`: no lk string compares the header name [I]; our UPEJ lk boots both the
  `BKEFS1S0CT00` header (`stock/boot.img`, the Magisk boot it ran Android from) and our `RUPEJ1J0CT00` images [E:
  `stock/unpack/boot.txt`, `build/mkboot.sh`, README "verified on the phone"].

## 6. What must be added for one image on 4058C/4058R and 4058E

| Item | Needed? | Why |
|---|---|---|
| Kernel config options | **no** | ours ⊇ every 4058R/E config [E §2] |
| Drivers | **no** | no 4058R/E kernel has a driver ours lacks [E §2] |
| DTS fragments / nodes | **no** | no 4058R/E node ours lacks [E §3] |
| Per-model dtbo or dtb selected by `flip-model`/lk | **no** | 4058E identical; 4058R/C differ only by a barometer node no model needs [E] |
| Per-model AVB footer donor | **no** (same 24 MiB size) | §5 [E/I] |
| Bootloader unlock on the target unit | **yes, [open]** | our image only boots on an unlocked lk (orange), as on our 4058G [E]; how a retail 4058R/C/E unit is unlocked, and whether its eFuse enforces SBC on lk, is not known |
| On-phone acceptance per model | **yes** | §7 |

Not kernel, but on the same path: per-family Android properties and carrier data
([tools/platform/multi-model](../../../tools/platform/multi-model/README.md)), and our stock
vendor tree (UPEJ) running against each unit's own modem patch level (4058R P14 era vs UPEJ P62) [open].

## 7. On-phone acceptance (per model; none done)

1. `uname -r` = `4.14.186-gf745a32-dirty`; `/proc/cmdline` has the unit's `androidboot.bootloader=U<NH|QK>…`,
   `verifiedbootstate=orange`; `/sys/firmware/devicetree/base` has `sn7326`, `mediatek,st7735s`, `bat_gm30` (and
   `spl07@77` on 4058E only).
2. Every key, lid open/close and the headset button reach the GUI with the codes in §4; the key legends match.
3. Main panel and outer display draw (`atag,videolfb` names a panel in §2); backlight, key backlight.
4. Suspend 10 min, then compare the clock with network time (NH62/NH6B-era lk, `arm,no-tick-in-suspend`, §3.1).
5. Charging on/off, battery % and the battery type picked by ID resistor; cameras (main + sub); Wi-Fi, BT, GNSS fix.
6. Reflash the unit's own stock `boot` afterwards and confirm stock Android still boots (rollback question, §5).

## 8. Not covered

The 4058R `R-top`/`NH6X` dumps were not re-read (4058C folder dumps carry the same NH62/NH6B/NH7A firmware). Kernel
behaviour without strings (e.g. changed constants inside a driver between builds) is not compared; only configs,
identifier strings and device trees were. Preloader/DRAM training per model is the unit's own and was not compared.

## 9. 4058L and T408DL (every build: PJE6, PJEE, PJEP; KEE7, KEEZ, KEFH, KEFS)

Same method (§1). **One image fits both, no kernel, config, driver or dts change** [E static]:

| Build | Kernel | IKCONFIG vs ours | Driver identifiers ours lacks | Base dtb vs ours | dtbo vs ours |
|---|---|---|---|---|---|
| PJE6, PJEE, PJEP (4058L) | `4.14.186-g9dacd81-dirty` | subset | none | **identical** `1aab6eade206` | **identical** `16113118be1b` |
| KEFH, KEFS (T408DL) | `4.14.186-gf745a32-dirty` (= ours) | identical | none | **identical** | **identical** |
| KEEZ (T408DL) | `4.14.186-g26e02e2-dirty` | subset (panel list without `gc9307p_2nd`) | none (merged string tails only) | = NH62/NH6B `27936046c578` (no `arm,no-tick-in-suspend`) | = NH62/NH6B/NH7A `cb0c1cd98af6` (no `spl07@77`) |
| KEE7 (T408DL) | `4.14.186-g954e8ca-dirty` | subset (same panel list) | `disp_validate_*` (as NH62: ioctl checks, not a driver) and function-name strings of its gc02m1 camera driver, which ours has too | = NH62/NH6B | `cf42ad5e80cf`: no `spl07@77` and **no `enable_gflip6_series` on the `bq24158` charger node** |

Panels: the KEE7/KEEZ lk probe `gc9307p_qvga_spi`, `st7789v_qvga_spi`; KEFH/KEFS also `gc9307p_2nd_qvga_spi`: all
three are in our kernel [E]. KEE7's own kernel has no `enable_gflip6_series` (KEEZ and later do): a KEE7-era unit's
own dtbo (lk applies it; we never replace a unit's dtbo) runs our charger driver without that flag, as its stock kernel
always charged. What the flag changes is not known from strings: **acceptance item for a KEE7-era T408DL**: charge
current and full-charge voltage on our kernel equal its stock's. Every Flip 2 model and every available build is covered.

