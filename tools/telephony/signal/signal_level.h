/* LTE signal level 0..4 exactly as stock AOSP 11 CellSignalStrengthLte.updateLevel (issue #1).
 * Per-carrier thresholds from the stock carrier config, written at SIM change to a small text file:
 *   lte_rsrp -115 -105 -95 -85        (CarrierConfig lte_rsrp_thresholds_int_array)
 *   lte_rsrq -20 -17 -14 -11          (lte_rsrq_thresholds_int_array)
 *   lte_rssnr -3 1 5 13               (lte_rssnr_thresholds_int_array, dB)
 *   lte_params 1                      (parameters_used_for_lte_signal_bar_int: 1 RSRP, 2 RSRQ, 4 RSSNR)
 * Missing file/lines = stock defaults. */
#ifndef FLIP_SIGNAL_LEVEL_H
#define FLIP_SIGNAL_LEVEL_H

typedef struct {
	int rsrp[4], rsrq[4], rssnr[4];
	int params;
	int rsrp_only, boost, range_count;
	int ranges[32][2];
} sig_cfg;

void sig_defaults(sig_cfg *c);
int sig_load(sig_cfg *c, const char *path); /* defaults first; 0 file read, -1 not present (defaults kept) */

/* Inputs straight from the stock RIL LTE signal fields (RIL_LTE_SignalStrength_v8 as flip-rild reads them):
 * signal_strength ASU 0..31 (99 = unknown), rsrp and rsrq as POSITIVE magnitudes (108 = -108 dBm; INT_MAX
 * unknown), rssnr in 0.1 dB (INT_MAX unknown). Returns 0..4; 0 also for "no signal/unknown". */
int sig_lte_level(const sig_cfg *c, int signal_strength, int rsrp, int rsrq, int rssnr);
int sig_lte_level_earfcn(const sig_cfg *c, int signal_strength, int rsrp, int rsrq, int rssnr, int earfcn);

#endif
