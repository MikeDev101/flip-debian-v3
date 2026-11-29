/* Native cell-info ABI of THIS phone's stock RIL (libmtk-ril via RIL_Init, as flip-rild receives it) for
 * RIL 109 GET_CELL_INFO_LIST responses and URC 1036 UNSOL_CELL_INFO_LIST.
 *
 * Proven from the stock binaries (docs in cell_info.md):
 *   - element stride 104 bytes (0x68): libmtk-ril RfxCellInfoData ctor (count = len / 104 via 0x4EC4EC4F>>5,
 *     calloc(n, 0x68)) and librilfusion convertRilCellInfoListToHal_1_5 (same division, "len < 0x68" reject).
 *     (The old vendor libril.so V1_0 path uses the 72-byte AOSP RIL_CellInfo_v12; NOT what flip-rild gets.)
 *   - common: +0x00 int type (1 GSM, 2 CDMA, 3 LTE, 4 WCDMA, 5 TD-SCDMA, 6 NR), +0x04 int registered (!=0),
 *     +0x08 int timeStampType, +0x10 u64 timeStamp, +0x60 int connectionStatus.
 *   - LTE: +0x18 mcc, +0x1C mnc (INT_MAX unknown), +0x20 mnc digit length (2/3), +0x24 ci, +0x28 pci, +0x2C tac,
 *     +0x30 EARFCN (one 16-byte vld1 copy ci..earfcn), +0x34/+0x38 char* operator long/short names (owned by the
 *     RIL; never dereferenced here), +0x40 signalStrength, +0x44 rsrp, +0x48 rsrq, +0x4C rssnr, +0x50 cqi,
 *     +0x54 timingAdvance (raw RIL units, as signal_level.h expects).
 * NOTE: stock's EARFCN boost (MtkServiceStateTracker.handlePollStateResultMessage) uses the DATA registration
 * CellIdentity (RIL 21), not this list; the registered LTE entry here is the same serving cell in practice.
 */
#ifndef FLIP_CELL_INFO_H
#define FLIP_CELL_INFO_H
#include <stddef.h>

#define CI_STRIDE 104
#define CI_TYPE_LTE 3
#define CI_MAX_ELEMENTS 64   /* bound: a list longer than this is treated as invalid */

typedef struct {
	int registered, mcc, mnc, mnc_len, ci, pci, tac, earfcn;   /* INT_MAX = unknown */
	int signal_strength, rsrp, rsrq, rssnr, cqi, timing_advance, connection_status;
} ci_lte;

/* Validate a RIL 109 / URC 1036 payload: 0 ok (n elements), -1 bad length/NULL. */
int ci_count(const void *data, size_t len, int *n);
/* First REGISTERED LTE element → *out; returns 1 found, 0 none, -1 invalid payload.
 * earfcn outside 0..262143 is reported as INT_MAX (unknown). */
int ci_serving_lte(const void *data, size_t len, ci_lte *out);
#endif
