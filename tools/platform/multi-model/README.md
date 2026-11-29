# One image for every TCL Flip 2 model: phase 1 (layout, model detection, per-model properties, carrier union)

Phase 1 of [docs/audit/variants/frankenstein.md](../../../docs/audit/variants/frankenstein.md).

**On the phone:** only our 4058G. There `flip-model` detects the 4058G at every boot (it feeds the E-Label, which
passed on the phone), and the stacked read-only vendor overlay it mounts on other models works on this kernel
(scratch directories). No other model has run any of this: their parts are host-tested only. Stage 1 (a complete
install from stock) boot-looped on the 4058G because it wrote a boot image footered for `boot` into recovery;
the images and their writers are fixed, and a complete stage 1 is not yet proven on a phone.

Each phone keeps its own modem (md1img/md1dsp), lk, preloader, tee, NVRAM/nvdata, proinfo and calibration: this
work never ships, flashes or writes any of them (per-model signing keys and the modem downgrade trap, matrix §6–7).

Files here: `test_multi_model.py` and the rescue suites (tests), `carrier-manifest.py` (the read-only tool that
produced the carrier evidence in §4). Run: `python3 -I tools/platform/multi-model/test_multi_model.py -v`.

## Phase 2 (2026-11-23): every family's own stock data, from its own super (built and host-tested; no other model's unit yet)

The full dumps of every model reached local disk (`~/flip2-variants/dumps`, 128 GB, private), so the [open] rows of
the matrix were read instead of guessed. Newest build of each family (`sources.tsv`): 4058G UPEJ (ours, the base),
4058R NH7A, 4058E QK6V, 4058L PJEP, T408DL KEFS.

What differs, measured (file manifests of vendor, system and product of all five, mounted read-only and hashed):
- **The 430 vendor files our image ships** (all verbatim stock copies): 4058L 41 differ, T408DL 78, 4058E 36,
  4058R 72. Among them the RIL (`libmtk-ril`, `librilfusion`, `libmtkrilutils`, `libmtk-rilop`), the IMS stack
  (`volte_*`, `libvolte_core_shr`), every TEE trustlet in `app/mcRegistry` (they pair with each unit's own `tee`),
  audio tuning (`audio_param`), the audio HAL (4058R, T408DL), the camera HAL and sensor tuning (T408DL, 4058R:
  other camera sensors), GNSS profiles and `mnld` (4058R), `gsm0710muxd` (4058R, T408DL). The 114 system files we
  ship are identical on all five.
- **Not the model's**: `lib/modules` and `firmware` differ too, but they pair with our one kernel, so ours stay.
- **Carrier tables** (`carrier-manifest.py` on PJEP, KEFS, QK6V): USP packs, SPN, plmn-list, CarrierConfig file set
  identical to ours or a subset; operator map 397 rows on 4058L/T408DL (ours 399); the emergency list differs on
  4058L (U.S. Cellular `*272911` on 20 networks); `vendor-apns-conf.xml` on T408DL/4058R has the older IPV6 roaming
  (ours, the newer IPV4V6, kept).
- **Properties** (each family's own build.prop, Android 11 order): 4058E is QK6V (`ro.vendor.tct.svn` 01011, was
  QK5Q 01007 from the older build); 4058L's firmware reports **`4058L1`** (the dump tool's summary said 4058L) with
  svn 01001; T408DL svn 01006 (both unknown before). New key `ro.product.publicname`: TCL FLIP 2 (4058G, T408DL),
  TCL CLASSIC (4058R), TCL Flip (4058E), TCL FLIP Plus (4058L): the stock Bluetooth stack (`libbluetooth.so` reads
  it) names the phone with it, and the hotspot's default name starts with it.
- **Messaging identity** (each family's own FPMessaging, disassembled privately): the same table in all five;
  model -> assets/<carrier>.properties (4058R/4058C AT&T, 4058L/4058L1 U.S. Cellular, T408DL TracFone, 4058E
  Canada) -> User-Agent and UAProf: `TCL_4058R-MMS/2.0/<build>` or `TCL_4058C-…` (by `ro.boot.opset` opa),
  `TCL-4058L/Android`, `4058E-MMS/2.0`, `T408DL-MMS/2.0` (`wst408dl` on Verizon SIMs), ours `4058G-MMS/2.0`.

What was built:
- `model-data.py` (in `build/extract-android-rt.sh`): from `sources.tsv` it writes every family's props
  (`build/rootfs-overlay/usr/share/flip/models/<family>.props`, generated, tracked), every vendor file that differs into
  `build/android-rt/models/<family>/vendor/` (4058E 27, 4058L 31, 4058R 62, T408DL 66 files; 75 MB), and the
  emergency list as the union of all five (4058L's entries now on every model: each entry names its networks).
  Everything it makes is checked against the tracked `overlays.sha256`; a missing stock input stops the build.
- `flip-model` mounts the family's overlay read-only over `/opt/android/vendor` before any vendor daemon starts and
  publishes `VENDOR=shared|overlay|missing|failed` in `/run/flip-device/model.env`.
- One shared reader of the served identity, `usr/local/lib/flip/flip_device.py`: CarrierConfig's `device` condition,
  the hotspot's `Build.DEVICE` and default name. Messaging (`tools/telephony/mms/stock_http.py`) follows the family's
  FPMessaging branch. `flip-bt` starts BlueZ with `Name = <publicname>` (it said "BlueZ 5.82" on every phone).
- Tests: `test_multi_model.py` (overlay mount per family with a stand-in mount, the ECC union, regeneration from the
  five real supers equal to `overlays.sha256` and to the tracked props), `test_stock_http.py` (each family),
  `test_carrier_config.py`, `test_flip_hotspot.py`, `test_bt_chip.py` (the name).

**APNs of every build (same day).** `merge-apns.sh` rebuilds `carriers.json` from scratch: the AOSP rows, then each
build's own `apns-conf.xml` (ours, the family newests, the older builds), each adding only networks no earlier file
covers (`--check` in the tests). Against phase 1 it adds one network: 312-140 (FirstNet's hotspot and MCPTT APNs,
from T408DL KEFS; 4058R NH62/NH6B have it too, NH7A dropped it).

**Per build, too (same day).** Within a family the RIL, the IMS stack and every TEE trustlet also change from build to
build (hashed on all 19 complete supers: e.g. 4058G UP2H, UPA1, UPBO, UPE1/UPE6/UPEJ each have their own RIL or IMS),
and a unit keeps the modem, lk and TEE of the build it had when our system was installed. So every build a dump
shows is read: `sources.tsv` lists all 19 (role base / family / build); an older build is stored as its delta over its
family's newest (`models/<family>/builds/<build>/vendor`, 9 to 30 files) with its own property values (`…/props`:
its incremental and `ro.vendor.tct.svn`, which the modem reads; e.g. 4058G UP2H 01001 … UPEJ 01006). `flip-model`
reads the build from the lk (U + build: UUPEJ1J0CT00 is UPEJ), stacks the build's delta over the family's files, and
serves its values after the family's; `BUILD=` and `BUILD_DATA=own|newest|none` say what the unit got (newest: a
build no dump showed). The mount itself is proven on the phone's kernel (4.14, our 4058G, 2026-11-23, scratch
directories in /run): three read-only layers stack in that order, a dedupe symlink resolves through them, writes are
refused, and the `/proc/mounts` line is what `flip-model` checks. Identical files are stored once (an absolute symlink under `/opt/android/models`): 121 MB in
all. The T408DL KEE7 dump's system `build.prop` inode is zeroed (damaged readback): its build id comes from its
vendor and product partitions, which are intact.

Not covered: no unit of another model has run it (each needs the acceptance below on a real phone); a unit on a build
no dump showed gets its family's newest files (`BUILD_DATA=newest`); stock
apps a model has and ours lacks (4058L Skyhook location and TCL Weather, 4058R's AT&T/Cricket remote unlock
(ALPS/RSU), per-carrier keyboards) are not reproduced; per-carrier ringtones (4058R AT&T/Cricket sets) are not shipped.

## What changed

| File | Change |
|---|---|
| `tools/lpsuper.py` (new) | Read-only parser for Android LP (dynamic partition) metadata 10.0–10.2: geometry and metadata checksums, primary→backup fallback, every slot copy, extent bounds/overlap checks, single `super` block device. `info`, `extract` (all extents in order, zero extents, refuses truncated images), `bringup` (slot check). Refuses (exit 3) anything it does not fully understand |
| `build/extract-android-rt.sh` | No more `dd skip=165888/571392/2048`: partitions come from the image's own LP metadata; optional `SUPER` argument (any model's complete super). The shared `android-props.defaults` drops model identity and per-family keys (`models/shared-exclude.txt`) |
| `tools/install-stage1-android.sh` | No more fixed `seek=1612`: reads the unit's first MiB of `super` (LP metadata) and its size (`blockdev`, i.e. the GPT), places the bring-up rootfs in the **last 436 MiB of super** only if no extent of any metadata copy reaches there and the sizes agree; re-checks after writing that the stock metadata is unchanged. Refuses unknown firmware families and an lk family that disagrees with the running stock `ro.product.model` |
| `build/initramfs/init` | The legacy root offset is `super size − 436 MiB` (from `/sys/class/block/*/size`), not `1612`. It cannot use LP metadata because stage 2 overwrites it with the golden root |
| `tools/install-stage2.sh` | Refuses a golden root that would overlap the bring-up slot |
| `build/rootfs-overlay/usr/local/sbin/flip-model` (new, POSIX sh) | Model detection before the vendor stack (run first in `flip-android start`) |
| `build/rootfs-overlay/usr/share/flip/models/` (new) | `models.tsv` (lk prefix → family → SKU prefixes, evidence level), `<family>.props` (5 families), `shared-exclude.txt` |
| `tools/telephony/merge-apn-db.py` + `carriers.json` | Several stock APN files, newest first, by network; adds 708-02 from 4058R NH7A |
| Docs | matrix corrections (§11 of flip2-matrix.md + `corrections_phase1` in the JSON), frankenstein status, FLASHING stage 1, APN merge, README "Models" row |

Why the slot is tail-relative instead of "first free MiB": the ramdisk must find the bring-up root after stage 2 has
destroyed the LP metadata, so the offset may only depend on the partition size. 436 MiB is the largest tail every
known layout leaves free (stock data ends ≤ 1611.63 MiB on all six layouts below); on a 2 GiB super it is 1612 MiB,
the same place as before. A unit whose OTA history put data in the tail is refused with the offending partition named.

## 1. Layout evidence

`lpsuper.py info` on every complete local super (sizes equal to the server listing):

| Layout | product | vendor | system | stock data ends |
|---|---|---|---|---|
| 4058G ours (UPEJ after OTAs; `dump/super.img`) | 1 MiB +83451904 | 84934656 +207618048 | 292552704 +1397362688 | 1611.63 MiB |
| 4058R NH6B (4058C unit) | 1 MiB +81485824 | 82837504 +205656064 | 289406976 +1352949760 | 1566.27 MiB |
| 4058R NH62 | same product/vendor as NH6B | | 289406976 +1292185600 | 1508.32 MiB |
| 4058R NH7A | 1 MiB +82124800 | 83886080 +205926400 | 290455552 +1356013568 | 1570.20 MiB |
| 4058E QK5Q | 1 MiB +81080320 | 82837504 +207433728 | 290455552 +1289347072 | 1506.62 MiB |
| 4058G UPEJ factory readback (server) | synthetic | **81788928 +207278080, 1685618688 +258048, 1688731648 +81920** [E server LP table] | synthetic, 2 extents | 1611.33 MiB |

All: LP 10.0, 2 slots × 64 KiB, primary+backup, single block device `super` of 2147483648 bytes. Our phone's extents
are exactly HEAD's dd numbers (tested). HEAD's `dd` on the UPEJ factory layout would have produced a different, corrupt
vendor image (tested). Regression on the real dump: HEAD's `extract-android-rt.sh` and the new one were run on
`dump/super.img`; the resulting `android-rt` trees are byte-identical except `android-props.defaults`, which lost
exactly the 28 identity/per-family lines listed in §3.

## 2. Model detection (`flip-model`)

| Signal | Read | Evidence |
|---|---|---|
| `androidboot.bootloader=U<PP>…` on `/proc/cmdline` | `UP`→4058G, `NH`→4058R/4058C, `QK`→4058E, `PJ`→4058L, `KE`→T408DL **[E]** (PJ: `UPJEP1P0CT00` in the 4058L1 PJEP lk, 2026-11-18; KE: `UKEEZ1Z0CT00`, `UKEFH1H0CT00`, `UKEFS1S0CT00` in the three T408DL OTA lk images, 2026-11-19) | lk strings: `UUPEJ1J0CT00` (ours, also on the live cmdline), `UNH62120CT00`/`UNH6B1B0CT00`/`UNH7A1A0CT00`, `UQK5Q1Q0CT00` |
| proinfo, 5 bytes at 0xa6 only | `4058G`, `4058C`, `4058E` **[E]** (our dump, three 4058C dumps, the 4058E dump); `4058R`, `4058L`, `T408D` **[I]** | strace test: one open, `lseek(166)`, exactly 5 bytes read |

Rules: the property set follows the **firmware family** (what that unit's stock Android reported: a 4058C runs and
reports 4058R); the published model follows the **SKU**. A SKU from another family (cross-flash) is published with
`MISMATCH=1`, properties still follow the firmware. Unreadable or garbage proinfo → the family's first model.
**Unknown or missing lk → `family=unknown` and no model properties at all** (the model file may still show a known
SKU, which claims nothing to the modem). Malformed cmdline values are rejected, never executed. Output:
`/run/flip-device/{model,family,model.env}` (`MODEL FAMILY LK_VERSION SKU_PREFIX SOURCE MISMATCH`), properties
appended once per boot to `/run/android-props` before the persisted and operator-pack values. Never fails the boot.

## 3. Per-model properties (only what the vendor stack reads)

Consumers found by scanning every ELF in `build/android-rt` for property names, plus the modem images
(`dump/md1img.img`, 4058R NH7A `md1rom.img`) and our own code:

| Key | Read by | 4058G | 4058R/C | 4058E | 4058L | T408DL |
|---|---|---|---|---|---|---|
| `ro.product.model` | `libmtk-ril.so`, `audio.primary.mt6739.so`, `libmtkcam_exif.so`, `libgraphicsenv.so`; modem (both) | 4058G | 4058R | 4058E | 4058L | T408DL |
| `ro.product.device` | `audio.primary.mt6739.so` | Gflip6_NA_OM | Gflip6_ATT | Gflip6_CAN | Gflip6_USCC | Gflip6_TF |
| `ro.build.version.incremental` | `libmtk-ril.so`; modem (both) | UPEJ | NH7A | QK5Q | PJEP | KEFS |
| `ro.vendor.tct.svn` | modem (both) | 01006 | 01003 | 01007 | – (unknown) | – (unknown) |
| `persist.vendor.disab2G` | `libmtk-ril.so`, `libmtk-rilop.so` | 3 | 1 | 3 | 3 | unset |
| `ro.vendor.mtk_log_hide_gps` | `mnld`, `mtk_agpsd` | 0 | 1 | 0 | 0 | 1 |
| `ro.vendor.tct.custom.testsim.sbpid` | UPEJ modem | 0 | unset | 0 | 0 | unset |

Sources: 4058G/4058R/4058E = the build.prop files inside the super (Android 11 order system → vendor → odm →
product, later wins), checked by a local test. 4058L/T408DL = the dump tool's `device.txt` (their supers are not
local): its vendor section matched the real vendor build.prop on 5 of 5 builds, its product section did not (svn
wrong on all 5), so `ro.vendor.tct.svn` is left unset for them rather than guessed. `ro.product.manufacturer`
(`TCL`, read by camera EXIF and the modem) is the same on every model and stays in the shared defaults.
`ro.vendor.mtk_md_sbp_custom_value` is effectively `0` on every build (see §11 of the matrix) and stays shared.

Shared defaults lose: `ro.product.{odm,vendor,system}.{model,name,device}`, `ro.build.{product,flavor,description,
display.id,version.incremental,sw_version,tf_modelnumber}`, `ro.{system,vendor,odm,bootimage}.build.{fingerprint,
version.incremental}`, `ro.tct.sys.ver`, `ro.vendor.tct.ver.{system,vendor}`, `ro.vendor.tct.cdma.less.device`,
`ro.vendor.mtk_log_hide_gps` (28 lines). None of the 26 not re-served is read by any stock binary or by our code.
For the 4058G nothing it had changes value; it **gains** `ro.vendor.tct.svn=01006`, `persist.vendor.disab2G=3` and
`ro.vendor.tct.custom.testsim.sbpid=0`, which stock sets in the product partition and HEAD's extraction never
loaded (audit L had already listed the last two as "add"). That is a behaviour change on our verified phone and
must be part of its acceptance.

## 4. Carrier data: union across models

`carrier-manifest.py` on UPEJ, NH62, NH6B, NH7A, QK5Q (sha256 of each table, private copies outside Git):

| Table | Result | Action |
|---|---|---|
| USP packs `usp-content-OP00/07/08/12/20/236`, `usp-info`, package lists | identical on all 5 | none (ours = union) |
| `ecc_list*.xml` (10 files), SPN tables, `plmn-list.conf`, `cdma_call_conf.xml` | identical on all 5 | none |
| CarrierExpress `operator_map_list` | UPEJ = QK5Q (399); 4058R 397 (no 311660/311882→OP08) | none (ours ⊇) |
| `vendor-apns-conf.xml` (SOS APNs) | same rows; 4058R has `roaming_protocol=IPV6` on 8 T-Mobile rows, UPEJ the newer `IPV4V6` | none (newer kept) |
| MtkCarrierConfig assets | UPEJ 532 ⊇ 530; 4058R's Cricket/FirstNet files add `carrier_metered_*_apn_types_strings`, UPEJ's AT&T/T-Mobile files add CNAP/T911 keys | none: no consumer of the metered keys in our stack; recorded |
| `apns-conf.xml` (stock APN DB) | differs per build; networks a model's build has and UPEJ's stock DB lacks: **708-02** (NH7A); NH62/NH6B also 312-140, which NH7A dropped | **added 708-02** from NH7A (2 rows replace 2 AOSP rows) |

Not covered: 4058L and T408DL supers (not local yet), 4058E QK6R/QK6V. Re-run `carrier-manifest.py` on each when
it arrives, then `merge-apn-db.py` with the new file appended.

## Tests (`test_multi_model.py`): 24 tests, all passing on this host (5aaede5 + diff)

Run: 15 s. Layout 10 (every real layout incl. the three-extent vendor, old-dd mismatch, zero extents, v10.2, backup
fallback, 10 refusal cases, truncated copy, slot refusals incl. a stale slot-1 copy, CLI exit codes, one constant
everywhere); initramfs 1 (the real ARM busybox under qemu: 6 sizes); stage 1 with a simulated phone 2 (install on
two layouts with stock bytes unchanged; 5 refusal cases write nothing); model 4 (15 cases × dash and bash, strace
5-byte read, once per boot, family data); propshim 2 (the real `propshim.c` built for the host: 4058R reaches the
vendor stack; unknown claims nothing, while HEAD's shared file leaks 4058G); APN 2; local dumps 3 (synthetic layouts
equal the real ones; family files equal the real build.prop values; shared defaults lose only identity). Skips: 0 on
this host. Mutations caught: reversed extent order (2 failures), disabled slot check (5), identity left in the
shared file (1). Existing suites still pass: `test_flip_carrier_ia` 9, `test_power_lifecycle` 18,
`test_fresh_release_image` 16, `test_flip_hotspot`. Gates: `tools/dup-lint.py` exit 0, `tools/ui-checks.sh` 0
findings. Local tests read `dump/`, `~/flip2-variants/dumps` and the extracted tables in
`~/.cache/flip2-franken/{bp,cm}` (private, 0700).

## Per-model acceptance (each on a real unit; none done)

1. Stage 1 on stock: prints `model family …` matching the box, the LP table, `VERIFIED super@<N>MiB` (N = size −
   436); the stock Android still boots afterwards if recovery is not entered.
2. First Debian boot from the bring-up root (`/run/flip-root` = `legacy`), then stage 2 and main boot.
3. `cat /run/flip-device/model.env`: `FAMILY` = firmware family, `MODEL` = SKU on the label, `MISMATCH=0`.
4. `grep -E '^ro.product.model|^ro.build.version.incremental|^ro.vendor.tct.svn' /run/android-props` equals §3;
   the modem log (`ccci`/RIL) shows the model it was given.
5. Registration, VoLTE call both ways, SMS/MMS, data on that model's carrier; a foreign SIM switches pack and back.
6. 4058G only: confirm the three gained properties (§3) change nothing visible (2G toggle, test-SIM SBP, IMEISV SVN).
7. Hash proinfo, nvdata, md1img, lk before and after 10 reboots: unchanged.
8. On each unit: `/run/flip-device/model.env` says `VENDOR=overlay` (`shared` on a 4058G on UPEJ), `BUILD=` its lk's
   build and `BUILD_DATA=own`; calls, VoLTE and texts as item 5 on that build's own RIL and IMS files.
9. A KEE7-era T408DL: charge current and full-charge voltage on our kernel equal its stock's (its own dtbo lacks the
   charger's `enable_gflip6_series`: docs/audit/variants/kernel-coverage.md §8).

## Risks and open points

- **Inferred mappings**: every lk prefix is now read from stock lk images (`PJ`→4058L on 2026-11-18, `KE`→T408DL on 2026-11-19); the `4058R`/`4058L`/`T408D` SKU prefixes are still
  [I]. Stage 1 cross-checks lk against the running stock model, so a wrong mapping refuses instead of installing.
- **Modem/property coupling**: the family file is the newest known stock build's tuple; a unit still on an older
  modem build sees a newer incremental/SVN than its own stock did. lk carries the unit's build (`LK_VERSION`), but a
  per-build table was not built.
- **4058L/T408DL values** come from `device.txt`, not from build.prop; `ro.vendor.tct.svn` unknown for both.
- **Deploy ordering**: the stripped `android-props.defaults` must never ship without `flip-model` and the models
  directory (else `ro.product.model` is empty). `configure-rootfs.sh` installs both; `flip-deploy.sh` ships the
  overlay but not the defaults, so a deploy alone keeps the old (4058G) defaults: correct on a 4058G only.
- **Our own code still hard-codes 4058G identity** (outside this bounded scope; the other models' apps were not
  read): `tools/telephony/mms/stock_http.py` (UA `4058G-MMS/2.0`, UAProf `4058g.rdf`),
  `tools/telephony/carrierconfig/carrier_config.py:33` (`DEVICE = "Gflip6_NA_OM"`),
  `tools/platform/hotspot/flip_hotspot.py:39,813` (`TCL FLIP 2`, `Gflip6_NA_OM`). Each must read
  `/run/flip-device` once the per-model stock apps are known.
- **`tools/install-stage1-android.sh` still defaults `ANDROID_SERIAL` to one handset's serial** (line 7, unchanged
  here so this diff carries no device identity). Remove the default when integrating.
- `build/build-all.sh` no longer builds `rootfs-432m.ext4` (known gap, fresh-release-image README); stage 1 refuses
  a missing or oversized image (`FLIP_BRINGUP_ROOTFS` overrides the path).
- `build/extract-radio-rt.py` and `tools/extract-stock-{audio,camera,thermal}.py` still read fixed
  `stock/{system,vendor}/*.img` paths; they should take an LP-extracted image (frankenstein §4).
- Kernel/dtb of 4058E, 4058L, T408DL KEE7 not compared; AVB footer donor per unit not done; vendor blob manifests
  per model not diffed (only the carrier tables above).
