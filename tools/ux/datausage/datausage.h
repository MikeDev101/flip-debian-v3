/* Mobile-data accounting (cost safety). C99, no daemon, no polling: the caller samples on
 * existing events (bearer up/down, network change, Settings › Data usage opened, shutdown, local midnight timer
 * if one already exists).
 *   du_sample(): add the bytes since the last sample of this interface instance. A new boot (boot_id) or a
 *     recreated interface (ifindex) counts from 0; a smaller value on the same instance is a 32-bit counter wrap
 *     (armhf /sys/class/net/<if>/statistics are unsigned long = 32 bit) when the old value was in the top quarter,
 *     otherwise a driver reset (counts from 0).
 *   Cycle: starts on billing day 1–28 at 00:00 local time (tz_offset_min from the caller; time-zone changes
 *     move the boundary, never roll back). Bytes sampled after the boundary go to the new cycle; the previous
 *     cycle total is kept for display.
 *   Accounts per SIM key (caller passes a hash, never the IMSI/ICCID); up to DU_MAX_SIMS, oldest dropped.
 *   du_check(): WARN once at warn_pct of the limit, LIMIT once at the limit, per cycle.
 */
#ifndef FLIP_DATAUSAGE_H
#define FLIP_DATAUSAGE_H
#include <stdint.h>

#define DU_MAX_SIMS 4
#define DU_MAX_IFACES 8

typedef struct du du;
enum du_event { DU_NONE = 0, DU_WARN = 1, DU_LIMIT = 2 };

du *du_open(const char *path);   /* missing file = empty; NULL on OOM */
void du_close(du *d);
int du_save(du *d);              /* atomic 0600; 0 ok */

void du_set_cycle_day(du *d, const char *sim, int day);              /* 1..28, default 1 */
int du_sample(du *d, const char *sim, const char *iface, int ifindex, const char *boot_id,
	      uint64_t rx, uint64_t tx, int64_t now_utc, int tz_offset_min);
uint64_t du_used(const du *d, const char *sim);                      /* this cycle, rx+tx */
uint64_t du_previous(const du *d, const char *sim);                  /* last cycle */
int64_t du_cycle_start(const du *d, const char *sim);                /* UTC seconds */
enum du_event du_check(du *d, const char *sim, uint64_t limit_bytes, int warn_pct);
#endif
