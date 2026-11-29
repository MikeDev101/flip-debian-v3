#ifndef FLIP_CAL_STORE_H
#define FLIP_CAL_STORE_H
#include "cal_rules.h"
/* Paths are roots, not files. Existing root must be a private ordinary directory.
 * A missing root is created mode0700 on save; unreadable/corrupt files are never overwritten.
 * UID bytes are hex encoded into the filename, collision-free and traversal-safe.
 */
typedef int (*cal_store_visit)(const struct cal_series *series, void *context);
/* Read returns0, or -1 errno. It never changes *out on failure. */
int cal_store_read(const char *root,const char *uid,struct cal_series *out);
/* Save: expected_sequence -1 create-only, otherwise matches current SEQUENCE exactly.
 * Increments SEQUENCE on successful publication and updates *series. Returns0 durable,
 * 1 published but directory sync unconfirmed, -1 untouched. ESTALE for a mismatched version.
 */
int cal_store_save(const char *root,struct cal_series *series,int64_t expected_sequence);
/* Delete verifies SEQUENCE, unlinks and fsyncs directory; returns0,1/-1 as save.
 * 1 is already removed, but durability not confirmed; never blindly retry destructive UI actions. */
int cal_store_delete(const char *root,const char *uid,unsigned expected_sequence);
/* Scan: one full series live at a time; callback pointer is valid only during that callback.
 * Missing root is empty; unreadable root fails. Invalid/unreadable event files remain on disk
 * and are counted in skipped. Callback nonzero stops and is returned unchanged.
 * Caller sees no more than2000 series; extra files fail E2BIG rather than disappear silently.
 */
int cal_store_scan(const char *root,cal_store_visit visit,void *context,unsigned *skipped);
#endif
