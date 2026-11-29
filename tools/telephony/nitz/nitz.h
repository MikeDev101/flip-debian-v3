/* Network time and zone (NITZ), modelled on the stock Android 11 NitzStateMachineImpl / TimeZoneSuggesterImpl.
 * Input: RIL URC 1008 NITZ_TIME_RECEIVED string "yy/mm/dd,hh:mm:ss(+|-)tz[,dst[,zone!name]]" (UTC; tz in
 * quarter hours; dst in hours) and the registered network's MCC. Zone data: the system tz database.
 * nitz_decide() changes the TZ environment variable while it works: call it from the short-lived flip-nitz
 * helper, not from a threaded daemon. */
#ifndef FLIP_NITZ_H
#define FLIP_NITZ_H
#include <stddef.h>
#include <stdint.h>
#include <time.h>
#include "nitz_parse.h"   /* nitz_data, nitz_parse(): shared with the radio adapter */

typedef struct {
	int have_time;        /* utc is valid (already advanced by age_ms) */
	int64_t utc;
	char zone[64];        /* "" = keep the current zone */
} nitz_decision;

/* ISO country ("us") for an MCC from the stock MccTable, NULL if unknown. */
const char *nitz_country(int mcc);
/* nitz may be NULL (network sent none: country-only rule).
 * iso: the serving country; NULL = not known yet; "" = a test network (MCC 001), the only case where stock
 *      picks a zone from the offset alone. With an unknown country the clock is set and the zone is left
 *      alone: an offset does not identify a place (UTC-5 is New York, Lima and Eirunepe).
 * current: the zone in use now ("" = none). Stock bias: when it fits the signal and the country it is kept,
 *      so a user in Detroit is not moved to New York and nobody is moved between equivalent cities.
 * now = current UTC, used for the country-only rule. zoneinfo = "/usr/share/zoneinfo" normally. */
void nitz_decide(const nitz_data *nitz, const char *iso, const char *current, int64_t age_ms, int64_t now,
		 const char *zoneinfo, nitz_decision *out);


/* Hardware clock (kept in UTC). Only ever given a time the network supplied and the decision accepted.
 * nitz_rtc_due: the two differ by more than the stock threshold. nitz_rtc_sync: read the RTC and write it only
 * when due, then read it back; 0 = already right, 1 = written and verified, -1 = failed (errno). */
int nitz_rtc_due(int64_t rtc_utc, int64_t utc);
int nitz_rtc_sync(const char *device, int64_t utc);

/* Settings > Date & time (stock Settings.Global auto_time / auto_time_zone, default on): /etc/flip/<name> under
 * root holds 0 or 1; a missing or unreadable file is on. */
int nitz_switch(const char *root, const char *name);

/* A manual date and time, "YYYY-MM-DD HH:MM:SS" local time, within the stock picker's range (2007-01-01 to
 * 2037-12-31, DatePreferenceController) and a real calendar day. 0 = valid (*out filled, tm_isdst -1). */
#define NITZ_MANUAL_MIN_YEAR 2007
#define NITZ_MANUAL_MAX_YEAR 2037
int nitz_manual_parse(const char *text, struct tm *out);

/* A manual set: the hardware clock is written and read back first, then the system clock is set, so a refused or
 * unverifiable RTC write leaves both clocks as they were. If the system clock then refuses the time, the RTC is
 * put back to the system's time. rtc NULL = no hardware clock (fixtures).
 * Returns 0 ok, -1 failed (errno); *rtc_state as nitz_rtc_sync (1 set, 0 kept, -1 failed, -2 not attempted,
 * 2 = put back after the system clock refused), *clock_state 1 set, -1 failed, 0 not attempted. */
int nitz_manual_set(const char *rtc, int64_t utc, int *rtc_state, int *clock_state);

/* The last network signal, kept so that turning a switch back on applies it at once (stock re-runs detection
 * with the latest suggestion when auto time or auto zone is enabled). One line "<boot ms> <mcc> <signal|->",
 * boot ms = when the network said it, on CLOCK_BOOTTIME. Written atomically; 0 ok, -1 failed (errno). */
int nitz_record_write(const char *path, int64_t said_boot_ms, int mcc, const char *text);
int nitz_record_read(const char *path, int64_t *said_boot_ms, int *mcc, char *text, size_t size);
#endif
