/* Native ABI of RIL 21 DATA_REGISTRATION_STATE on this phone's stock libmtk-ril, as flip-rild receives it, and a
 * bounded serving-LTE EARFCN reader. This is the source stock uses for the LTE RSRP EARFCN boost
 * (MtkServiceStateTracker.handlePollStateResultMessage → NetworkRegistrationInfo.getCellIdentity → getLteEarfcn).
 *
 * Proven from librilfusion (data_registration.md): response length must be exactly 0x70 (112) bytes;
 *   +0x00 regState, +0x04 rat, +0x08 reasonDataDenied, +0x0C maxDataCalls (one 16-byte copy),
 *   +0x10 RIL_CellIdentity_v16: +0x10 cellInfoType (1 GSM, 2 CDMA, 3 LTE, 4 WCDMA, 5 TD-SCDMA, 6 NR),
 *         union at +0x18 (8-byte aligned): LTE mcc +0x18, mnc +0x1C, mnc length +0x20, ci +0x24, pci +0x28,
 *         tac +0x2C, EARFCN +0x30 (one 16-byte copy ci..earfcn), char* alphaLong +0x34, char* alphaShort +0x38
 *         (RIL-owned, never dereferenced), bandwidth +0x3C.
 */
#ifndef FLIP_DATA_REGISTRATION_H
#define FLIP_DATA_REGISTRATION_H
#include <stddef.h>

#define DR_RESPONSE_LEN 0x70
#define DR_TYPE_LTE 3

typedef struct {
	int reg_state, rat, reason_denied, max_data_calls;
	int cell_type;                     /* identity type */
	int mcc, mnc, mnc_len, ci, pci, tac, earfcn, bandwidth;   /* LTE only; INT_MAX unknown */
} dr_info;

/* Parse a RIL 21 response. 0 ok, -1 wrong length/NULL. LTE fields set only when cell_type == 3. */
int dr_parse(const void *data, size_t len, dr_info *out);
/* Serving LTE EARFCN for the boost: registered (home 1 or roaming 5), LTE identity, 0..262143; else -1. */
int dr_serving_earfcn(const void *data, size_t len);
#endif
