/* ETWS primary notification (earthquake/tsunami first warning). Stock: modem "+ETWS: <type>,<id>,<serial>,
 * "<plmn>"[,"<security>"]" -> RIL URC 3010 with this 20-byte struct -> MtkEtwsNotification.getEtwsPdu(), which
 * builds the 56-byte TS 23.041 primary page: serial, message id, warning type (each the low 16 bits, big
 * endian), then 50 bytes of security information. We build the same page and hand it to the ordinary alert
 * path, so storage, de-duplication and presentation are shared with URC 1021.
 * Evidence: docs/telephony/D-emergency-alerts.md. */
#include <ctype.h>
#define ETWS_URC 3010
#define ETWS_PAGE 56
struct etws_notification { int warning_type, message_id, serial; const char *plmn, *security; };
_Static_assert(sizeof(void *) != 4 || sizeof(struct etws_notification) == 20, "stock RIL_CBEtwsNotification");

static int etws_page(const void *data, size_t size, unsigned char page[ETWS_PAGE])
{
    const struct etws_notification *n = data;
    if (!n || size != sizeof *n) return 0;
    memset(page, 0, ETWS_PAGE);
    page[0] = (unsigned char)(n->serial >> 8); page[1] = (unsigned char)n->serial;
    page[2] = (unsigned char)(n->message_id >> 8); page[3] = (unsigned char)n->message_id;
    page[4] = (unsigned char)(n->warning_type >> 8); page[5] = (unsigned char)n->warning_type;
    const char *hex = n->security;
    for (size_t i = 0; hex && i < ETWS_PAGE - 6; i++) {
        unsigned value;
        if (!isxdigit((unsigned char)hex[2 * i]) || !isxdigit((unsigned char)hex[2 * i + 1]) ||
            sscanf(hex + 2 * i, "%2x", &value) != 1) break;
        page[6 + i] = (unsigned char)value;
    }
    return 1;
}

static void etws_received(const void *data, size_t size)
{
    unsigned char page[ETWS_PAGE];
    if (!etws_page(data, size, page)) { event("ERROR ETWS notification malformed"); return; }
    cb_received(page, sizeof page);
}
