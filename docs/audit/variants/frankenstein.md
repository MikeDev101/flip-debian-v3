# One Debian image for every TCL Flip 2 variant ("Frankenstein" design)

State: built ([tools/platform/multi-model/](../../../tools/platform/multi-model/README.md)): layout reading, model
detection, per-family properties, per-family vendor overlays and the carrier union. On the phone the 4058G detects
itself (`model.env`: 4058G, build UPEJ, no overlay on the base family); no other model has run it. Two points differ
from the first form of the rule in §2: the result is published in `/run/flip-device/` (`model`, `family`,
`model.env`), and an unknown family gets **no** model properties instead of the 4058G set. Evidence comes from
[flip2-matrix.md](flip2-matrix.md) (section numbers below point there). Labels: **[E]** evidence, **[I]** inference,
**[open]** not yet read.

Goal: one image that boots and runs correctly on 4058G, 4058R, 4058C, 4058E, 4058L and T408DL, on every firmware
version they ship. It must pick each phone's own model, carrier and region behaviour from data, with no per-model
code paths.

## 1. What is already common (no selection needed)

| Piece | Why it can be shared | Evidence |
|---|---|---|
| SoC, 1 GiB DRAM, eMMC partition table (45 partitions, same offsets) | identical | §2, §8 [E 4058G vs 4058R/C; I others] |
| Kernel 4.14.186, base dtb, single-entry dtbo | newest build (KEFS kernel, UPEJ dtb/dtbo) is a strict superset of 4058R NH6B. Panels (GC9307P, second-source GC9307P, ST7789V3A; outer GC9104P/ST7735S), cameras (GC02M1, GC5035), SN7326 keypad and bq24158 charger are all **probed at runtime** | §5 [E] |
| Cross-model kernel | our 4058G has run Debian on a **T408DL KEFS** kernel+dtb from the start | §5 [E] |
| Modem project | one modem build line (`MOLY.LR12A.R3.MP.V179.5`, `LWCTG_R3_6739`) on every model; patch level differs | §3, §7 [E 2 models] |
| SBP / operator selection | no build pins an SBP (`ro.vendor.mtk_md_sbp_custom_value=0` everywhere). The carrier is chosen at runtime via `CXP_SBP`, which is our existing `flip-carrier-pack` lever | §4 [E] |
| RAT / IMS feature props | identical on all 25 dumps | §4 [E] |

So the hardware side is effectively **one board** with probed second sources. The per-model part is firmware
identity, signatures, and carrier/region data.

## 2. How the running phone identifies its model

Stock Android does not detect its model from hardware. The model is whatever the installed `super` says
(`ro.product.*`), and TCL builds a separate super per model [E §4]. Debian replaces super, so we need signals that
survive: the **stock bootloader chain and the factory partitions, which we never write**.

| Rank | Signal | Read from | What it gives | Evidence |
|---|---|---|---|---|
| 1 | `androidboot.bootloader=U<SWVER>` | `/proc/cmdline` (stock lk writes it) | **firmware family**: `UP…`→4058G, `NH…`→4058R/C (ATT firmware), `QK…`→4058E, `PJ…`→4058L, `KE…`→T408DL; and the lk version | our phone: `UUPEJ1J0CT00` [E: its `/proc/cmdline`]; `UNH6B1B0CT00` inside the 4058R lk [E]; prefixes match `ro.tct.sys.ver` on every dump [E §3]. Mapping for E/L/TF lk strings [I, their lk not read] |
| 2 | CUREF / SKU in proinfo | `/dev/block/by-name/proinfo`, read-only, prefix at 0xa6, full SKU field at 0xa3 | **exact SKU**: splits 4058C from 4058R (same firmware) and the 4058G SKUs | our unit and the 4058C unit [E §8] |
| 3 | `androidboot.curef=` / `cucode=` / `opset=` | `/proc/cmdline` | SKU, operator set (only ATT-family lk passes them) | 4058R lk strings [E]; absent from 4058G lk [E] |
| 4 | component records in proinfo (camera, LCD, battery, eMMC) | proinfo 0x20000 region | which second-source parts this unit has (diagnostics only; kernel probes them anyway) | [E §8] |

Rule: `flip-model` (new, tiny, runs in the initramfs before anything stock starts) reads 1 and 2. It writes
`/run/flip/model.json` (`family`, `sku_prefix`, `lk_version`) and selects `/usr/share/flip/models/<family>/`.
If the two disagree (for example an `UP` lk on a `4058C` SKU after a cross-flash), it trusts the **lk family**
for firmware-coupled data (props the modem reads, signatures) and the **SKU** for region and branding. It logs
the mismatch. If neither is known it boots with the 4058G set and shows "Unknown model" in Settings ▸ About. It
never stops boot. No serial or IMEI is read: the proinfo read takes 16 bytes at 0xa3.

## 3. What must be selected per model

| Piece | Selection | Where it comes from | Status |
|---|---|---|---|
| **Modem** md1img/md1dsp, NVRAM (nvdata, protect1/2), calibration | **none: always the unit's own installed partitions**. Never ship or flash a modem. Model-specific signatures [E §6] and the SWCHANGE downgrade trap [K, §7] make cross-flashing a modem a brick or SMS-loss risk | the phone | design rule |
| lk, preloader, loader_ext, tee, spmfw, mcupmfw, logo | none: the unit's own. Per-model signing keys [E §6] | the phone | design rule (already `N` in `docs/audit/H-partitions.md`) |
| Kernel + dtb + dtbo | one: the newest superset (today KEFS kernel + UPEJ dtb/dtbo = what we ship) | repo | [E 4058G, 4058R/C]; [open] E/L boot images |
| Android property set handed to stock blobs (`android-props.defaults` for `libpropshim`) | **per family**: `ro.product.*` identity, `ro.build.*`, `ro.vendor.tct.*`, `persist.vendor.disab2G`, locale/region, `ro.com.android.dataroaming`/`prov_mobiledata`, `ro.vendor.tct.custom.testsim.sbpid`. The modem reads `ro.product.model`, `ro.product.manufacturer`, `ro.build.version.incremental`, `ro.vendor.tct.svn` [E §7], so a 4058R must not say "4058G" | each model's build.prop (extracted at build time; ~560 lines, ~20 KB each) | props known for all 25 dumps [E]; the files are not in the repo (stock data) |
| Carrier data: operator map (CXP), USP operator packs, APNs, CarrierConfig, carrier_list, ECC lists, IMS (mdota, volte_*) | **union** of every model's data. Selection stays per SIM through `flip-carrier`/`flip-carrier-pack` (already data-driven). Per-model defaults (factory `CXP_SBP` backup, roaming default) come from the unit and the family set | each model's vendor/system | every family read [E §10, §11] |
| Vendor blobs (`build/android-rt`: RIL, ccci, wmt/wlan/bt, gnss, audio HAL and params, camera HAL/tuning, thermal, fuel gauge) | **not shared** (measured): 36 to 78 of the 430 shipped files differ per family. Per-family overlay files under `/opt/android/models/<family>/vendor`, one read-only overlayfs mount over the shared tree by `flip-model`; kernel modules and firmware stay ours (they pair with our kernel) | each model's vendor (`model-data.py`) | **[E]** |
| Region/branding defaults (time zone, locale, 2G toggle policy, ringtone set) | per SKU | family set + SKU | [E §4] |
| Boot-image AVB footer | per unit: `tools/avb-footer.py` needs a footer donor of the same partition size. Today it is `stock/boot.img` (KEFS) | at install time, read the unit's own boot/recovery footer instead of the repo copy | design change |

## 4. Build and install changes

| File | Change | Why |
|---|---|---|
| `build/extract-android-rt.sh` | Replace the hard-coded `dd skip=165888 / 571392 / 2048` extents with an LP-metadata reader (`lpunpack`, or a small read-only LP/ext4 reader) taking `SUPER` and `FAMILY` arguments. Write `android-rt/` (shared) plus `models/<family>/android-props.defaults` and the family's carrier files | Those extents are our phone's OTA history. The UPEJ factory readback places vendor at another offset **in three extents** (`81788928+207278080`, `1685618688+258048`, `1688731648+81920`) [E: LP table]. A single `dd` would produce a corrupt image on any other unit or dump |
| `tools/extract-stock-{audio,camera,thermal}.py`, `tools/build-boot-art.py` | Take the image path (or the LP reader) instead of `stock/{vendor,system}/*.img`. With `--compare FAMILY`, report files that differ from the shared set | per-family overlays only where the data proves a difference |
| `tools/build-carrier-data.py` + `flip-carrier`/`carrier_pack.py` | Merge every family's operator map and USP packs into one dataset with provenance (`family`, file, sha). Keep the per-SIM selection as it is | all carriers, all models |
| `build/configure-rootfs.sh` | Install `/usr/share/flip/models/<family>/` and the `flip-model` service | |
| `build/initramfs/init` | Run `flip-model` (cmdline + 16-byte proinfo read) before `android-shim` loads properties. Point `/run/android-props` defaults at the family file | the modem must see the right model before `ccci_mdinit` |
| `build/mkboot.sh` | Keep one kernel/dtb/dtbo. `--board` is informational (`RUPEJ1J0CT00` today); set it to a neutral build id [I: lk does not check it, verify] | |
| `tools/install-stage1-android.sh` | (a) Read `ro.product.vendor.model` and the lk version from the running stock Android, then refuse unknown families. (b) Compute the free tail of `super` from the unit's own LP metadata instead of the fixed `seek 1612 MiB`. (c) Save the unit's boot/recovery AVB footers for `avb-footer.py`. (d) Optional: hash the unit's own vendor files against the family manifest and record the result | (b) the stock extents end at about 1611.2 MiB on the UPEJ readback [E], so 1612 MiB happens to be safe on that layout only. A super grown by OTAs can reach past it, and stage 1 would then overwrite live stock data |
| `docs/FLASHING.md`, README "What works now" | Model matrix with "built", "host-tested", "verified on <model>" per row | honest status |

An alternative to shipping the union is to **harvest at install time**: stage 1 copies the unit's own vendor blobs
and carrier files from its intact stock super into `/opt/android`. That gives an exact match per unit and no
redistribution. Its cost: install needs an intact stock super, and units cannot be reproduced from the repo.
Recommendation: ship the union (reproducible and testable on the host). Use the harvest only as a check: the
manifest hash compare in stage 1 (d).

## 5. Size cost (estimate)

Today `build/android-rt` is 132 MB (vendor 79 MB, apex 30 MB, system 19 MB, media 4.9 MB) and the props file is 20 KB.
- Per-family props and carrier deltas: ~5 × (20 KB props + ≤1 MB carrier XML) ≈ **≤ 5 MB** [I].
- Vendor blobs: 0 MB if the manifests match. Worst realistic case, per-family audio/camera tuning and IMS configs:
  ~3–8 MB per family, ≈ **≤ 30 MB** [I]. Whole duplicate vendor trees are not acceptable, so overlays carry only
  the files that differ.
- Kernel: no change (one image).

## 6. Evidence still needed

1. boot/dtbo/lk of 4058E, 4058L and T408DL KEE7 (the vendor_boot generation): confirm the kernel superset and the
   `U<family>` lk string for each.
2. Each model's `CXP_SBP` factory value. This needs explicit approval, because it sits in a per-device partition.

## 7. Risks

| Risk | Severity | Mitigation |
|---|---|---|
| Modem/NVRAM mismatch: cross-flashed modem firmware, or SWCHANGE downgrade breaking SMS | high | never ship or flash modem images; use the unit's own. Record `lk_version` + modem version in `/run/flip/model.json` and flag a cross-flashed unit (family mismatch) in About |
| Per-model secure-boot keys (lk/modem/spmfw signed per model) | high (brick) | never write those partitions (already rule `N`). The design needs no bootloader-chain change |
| Locked retail units | high | our boot image needs an unlocked bootloader on every model. How 4058R/E/L/T408DL unlock is **[open]**. A modified 4058R set whose patched lk boots hints those units do not enforce SBC [I] |
| AVB footer donor from another model (our KEFS boot on 4058G works today) | medium | use each unit's own footer at install (§3). Test the orange-state boot on each family |
| Anti-rollback: boot AVB rollback index differs per build (KEFS 5, NH6B 2) | medium | unlocked units do not enforce it [I]. Never downgrade preloader/lk/tee (eFuse `IMG_VER`). We do not touch them |
| Kernel lacks a driver another model needs | medium | [kernel-coverage](kernel-coverage.md) |
| Super layout differs per unit (OTA history) | medium | LP-metadata parsing everywhere (§4). No fixed extents, no fixed tail offset |
| Wrong model identity sent to the modem or network (IMS user-agent, IMEISV path) | medium | per-family property set (§3) |
| Region defaults (CA vs US: wificountrycode absent on 4058E) | low | per-SKU defaults; Wi-Fi regulatory from SKU |

## 8. Acceptance per model (to run on a real unit of each)

1. Boot to Home. Check `/run/flip/model.json`: family and SKU prefix match the box label.
2. Main and outer display, keypad (all keys and the lid), camera, charging, battery %, Wi-Fi, BT, GNSS fix.
3. SIM of that model's carrier (AT&T/Cricket for 4058R/C, a Canadian SIM for 4058E, US Cellular for 4058L,
   TracFone family for T408DL and 4058G): registration, VoLTE call both ways, SMS both ways, MMS, data, 911 test
   number per carrier rules, emergency alerts.
4. A foreign SIM on each (all carriers, always): the CXP/USP switch picks the right pack and reverts cleanly.
5. Reboot 10×, then power loss during boot: model detection stays stable and no stock partition changes (hash
   proinfo/nvdata/md1img before and after).

Nothing in this document has been verified on any model other than the 4058G, and on the 4058G only the current
single-model build has been.
