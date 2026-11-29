/* H4 framing shared by stpbt-vhci (static glibc) and flip-bt-chip (bionic): header-only, no libc calls. */
#ifndef FLIP_H4_H
#define FLIP_H4_H
#include <stddef.h>
#include <stdint.h>

#define H4_CMD 0x01
#define H4_ACL 0x02
#define H4_SCO 0x03
#define H4_EVT 0x04
#define H4_MAX 4096                         /* the bridge's packet limit before this header (larger ACL never seen) */

/* Bytes still needed to complete the packet in buf[0..len); 0 when complete; -1 for an unknown type or a
 * packet larger than H4_MAX (the caller resynchronises). */
static inline int h4_need(const uint8_t *buf, size_t len)
{
    if (len < 1) return 1;
    size_t hdr;
    switch (buf[0]) {
    case H4_EVT: hdr = 2; break;
    case H4_ACL: hdr = 4; break;
    case H4_SCO: case H4_CMD: hdr = 3; break;
    default: return -1;
    }
    if (len < 1 + hdr) return (int)(1 + hdr - len);
    size_t plen = buf[0] == H4_EVT ? buf[2] : buf[0] == H4_ACL ? (size_t)(buf[3] | buf[4] << 8) : buf[3];
    size_t total = 1 + hdr + plen;
    if (total > H4_MAX) return -1;
    return len >= total ? 0 : (int)(total - len);
}

/* Feeds bytes into a reassembly buffer of H4_MAX bytes; calls packet() for each complete packet. Bytes that
 * cannot start a packet are dropped one at a time and counted, so the stream resynchronises on the next type
 * byte. Returns the first non-zero packet() result (the caller stops), else 0. */
struct h4_reader { uint8_t buf[H4_MAX]; size_t len; unsigned long dropped; };

static inline int h4_feed(struct h4_reader *r, const uint8_t *in, size_t n, int (*packet)(void *, const uint8_t *, size_t), void *ctx)
{
    for (size_t i = 0; i < n; i++) {
        r->buf[r->len++] = in[i];
        int need = h4_need(r->buf, r->len);
        if (need < 0) { r->dropped += r->len; r->len = 0; continue; }
        if (need == 0) {
            size_t len = r->len;
            r->len = 0;
            int stop = packet(ctx, r->buf, len);
            if (stop) return stop;
        }
    }
    return 0;
}
#endif
