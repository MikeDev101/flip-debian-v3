# RIL 21 DATA_REGISTRATION_STATE native ABI on this phone — evidence

| Fact | Evidence (stock vendor binaries) |
|---|---|
| fixed 112-byte struct (not strings) | librilfusion `radio::getDataRegistrationStateResponse` @0x55788: every HAL branch tests `cmp len, #0x70` before converting (string helpers exist only for the other length) |
| +0x00..+0x0C regState, rat, reasonDataDenied, maxDataCalls | same function @0x55aea: `vld1.32 {d16,d17},[fp]!` copies the first 16 bytes into the HAL DataRegStateResult, `fp` then = response+0x10 |
| +0x10 RIL_CellIdentity_v16 | that advanced pointer is the 2nd argument of the cell-identity filler; libmtk-ril `RfxDataRegStateData::RfxDataRegStateData` @0x156789 reads `[+0x10]` and checks `<= 6` |
| identity type 1..6 | `fillCellIdentityResponse_1_5` @0x5474c: `ldr r0,[r5]; subs #1; cmp #5; tbh` → GSM 0x54794, CDMA 0x5481a, **LTE 0x548a6**, WCDMA 0x54946, TD-SCDMA 0x549d8, NR 0x54a66 |
| union 8-byte aligned at identity+8 | LTE branch `ldr r0,[r7,#8]!` (mcc), `[r5,#0xc]` mnc, `[r5,#0x10]` mnc length (`cmp #3`/`#2`) |
| **LTE ci/pci/tac/EARFCN** | converged LTE path @0x54c88: `add r0, r7, #0xc` (= identity+0x14); `vld1.32 {d16,d17}` → ci +0x14, pci +0x18, tac +0x1C, **earfcn +0x20** |
| operator names, bandwidth | `[r5,#0x24]`, `[r5,#0x28]` → hidl strings (alphaLong, alphaShort; RfxDataRegStateData asprintf-copies response +0x34/+0x38); `[r5,#0x2c]` → bandwidth |

Response-relative: LTE mcc +0x18, mnc +0x1C, mnc length +0x20, ci +0x24, pci +0x28, tac +0x2C, **EARFCN +0x30**,
names +0x34/+0x38 (RIL-owned char*), bandwidth +0x3C.

Stock use: `MtkServiceStateTracker.handlePollStateResultMessage` (data registration poll) →
`NetworkRegistrationInfo.getCellIdentity()` → `getLteEarfcn` → `updateServiceStateLteEarfcnBoost`.
Reader: `dr_serving_earfcn()` returns the EARFCN only when registered (1 home / 5 roaming) on an LTE identity and
0..262143; otherwise -1 (no boost). Tests: `test_data_registration.c` (12 checks, incl. wrong lengths, unaligned).
