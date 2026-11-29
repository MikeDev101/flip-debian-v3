# Cell-info native ABI (RIL 109 / URC 1036) on this phone — evidence

flip-rild dlopens `/vendor/lib/libmtk-ril.so` (`RIL_Init`), so it receives the same buffer the stock HIDL
service `librilfusion.so` receives.

| Fact | Evidence (stock binaries, vendor partition) |
|---|---|
| stride **104** (0x68) | libmtk-ril `RfxCellInfoData::RfxCellInfoData(void*,int)` @0x155d5c: `umull` by 0x4EC4EC4F, `lsr #5` (÷104), `calloc(n, 0x68)`, deep copy loop `adds r7,#0x68`; librilfusion `convertRilCellInfoListToHal_1_5` @0x5bb78: same ÷104, `cmp r6,#0x68; blo reject` |
| not 72 | vendor `libril.so` (old V1_0 `radio::getCellInfoListResponse` @0x254d0, `cellInfoListInd` @0x2a949) divides by 72 (0x38E38E39>>4) = AOSP RIL_CellInfo_v12; that library is not on flip-rild's path |
| type switch | `_1_5` @0x5bc62: `type-1`, `cmp #5`, `tbh` → GSM 0x5bc78, CDMA 0x5bcea, LTE 0x5bd62, WCDMA 0x5bdea, TD-SCDMA 0x5be5a, NR 0x5bed6 |
| common fields | base register fp = elem+0x30: `[fp,-0x30]` type, `[fp,-0x2c]` registered (`!=0`), `[fp,-0x28]` timeStampType, `[fp,+0x30]` connectionStatus (elem+0x60) |
| LTE identity | mcc `[fp,-0x18]` (+0x18, compared with INT_MAX), mnc +0x1C, mnc length +0x20 (`cmp #3`/`#2` → %03d/%02d); `sub.w r0,fp,#0xc; vld1.32 {d16,d17}` @0x5c24c copies **ci +0x24, pci +0x28, tac +0x2C, EARFCN +0x30**; operator names `[fp,#4]`/`[fp,#8]` = +0x34/+0x38 (char*, also asprintf-copied by RfxCellInfoData) |
| LTE signal | `[fp,#0x10..#0x24]` @0x5c27a.. = +0x40 signalStrength, **+0x44 rsrp**, +0x48 rsrq, +0x4C rssnr, +0x50 cqi, +0x54 timingAdvance |
| GSM (for contrast) | lac +0x24, cid +0x28, arfcn +0x2C, bsic +0x30 (`strb`), names +0x34/+0x38, signal +0x3C.. |

Stock EARFCN boost source: `MtkServiceStateTracker.handlePollStateResultMessage` → `NetworkRegistrationInfo
.getCellIdentity()` of the **data registration** poll (RIL 21) → `getLteEarfcn` → `updateServiceStateLteEarfcnBoost`.
The registered LTE entry of the cell-info list is the serving cell; using RIL 21's identity would be exact.

Extractor: `cell_info.c/.h` (`ci_serving_lte`, bounded to 64 elements, never dereferences the name pointers,
EARFCN outside 0..262143 → INT_MAX). Fixtures: `test_cell_info.c` (11 checks incl. 72-byte rejection, unaligned).
