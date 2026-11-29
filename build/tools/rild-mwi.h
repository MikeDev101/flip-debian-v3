/* Voicemail waiting over IMS: stock URC 3098 (parts of an RFC 3842 message-summary) ->
 * the same persistent state the SMS indications write (count, -1 = waiting, 0 = none).
 * The body may carry the subscriber's account URI and is never logged.
 * docs/telephony/I-voicemail-mwi.md. Single translation unit build. */
#include "../../tools/telephony/voicemail/mwi.h"
#include "../../tools/telephony/voicemail/mwi.c"
#include "../../tools/platform/atomic-file/flip_write_file.h"   /* the one durable file writer */
static mwi_assembly mwi_parts;

static int mwi_store(int state)
{
    const char *path = getenv("FLIP_VOICEMAIL_STATE");
    char text[16];
    int length = snprintf(text, sizeof text, "%d\n", state);
    /* Replaced but not confirmed on disk still counts as stored: the indicator is right now, and the network
     * repeats the indication. */
    enum flip_write_result stored=flip_write_file(path ? path : "/var/lib/flip/radio/voicemail",text,(size_t)length,0640);   /* the GUI (group radio) reads it */
    if(stored==FLIP_WRITE_UNCONFIRMED)event("ERROR voicemail state sync unconfirmed");
    return stored==FLIP_WRITE_FAILED ? -1 : 0;
}

/* Caller holds mutex. */
static void mwi_received(const void *data, size_t size)
{
    if (!data || size % sizeof(char *)) return;
    int complete = mwi_feed(&mwi_parts, data, size / sizeof(char *));
    if (complete < 0) { event("ERROR malformed voicemail indication"); return; }
    if (!complete) return;
    int state = mwi_summary(mwi_parts.body);
    if (state == -2) return;                    /* not a message-summary: leave the indicator alone */
    char line[64];
    snprintf(line, sizeof line, mwi_store(state) ? "ERROR voicemail state not saved" : "+FLIPVOICEMAIL: %d", state);
    event(line);
}
