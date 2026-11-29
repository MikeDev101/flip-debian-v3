/* Voicemail waiting over IMS: stock RIL URC 3098 LTE_MESSAGE_WAITING_INDICATION, handled as the stock
 * ImsService does (ImsEventPackageAdapter.handleLetMessageWaiting), then RFC 3842 message-summary.
 * Dependency-free C99, no allocation. docs/telephony/I-voicemail-mwi.md
 * URC payload: char *[5 or 6] = { call id, type, part index (1-based), part count, data, [phone id] }.
 * Data arrives with CR, LF and '"' written as <ascii_13>, <ascii_10>, <ascii_34>. */
#ifndef FLIP_MWI_H
#define FLIP_MWI_H
#include <stddef.h>

#define MWI_URC 3098
#define MWI_BODY_MAX 4096

typedef struct { size_t used; int next, total; char body[MWI_BODY_MAX]; } mwi_assembly;

/* Feed one URC. Returns 1 when the body is complete (NUL-terminated in a->body, tags decoded),
 * 0 when more parts are expected, -1 when the URC is malformed/out of order (assembly reset). */
int mwi_feed(mwi_assembly *a, const char *const *strings, size_t count);
/* RFC 3842 summary -> state: > 0 new voice messages (capped at 255), -1 waiting with unknown count,
 * 0 none. Returns -2 when the body has no Messages-Waiting line (leave the state unchanged). */
int mwi_summary(const char *body);
#endif
