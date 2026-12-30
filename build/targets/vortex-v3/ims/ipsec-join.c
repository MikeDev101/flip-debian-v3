/* SIP's IPsec inside Wi-Fi calling's tunnel: what stock's ipsec_mon (vendor/bin) is for, done the Linux way.
   Over Wi-Fi the IMS programs' SIP is protected twice: by SIP's own IPsec (sec-agree, transport mode, policies and
   SAs from volte_stack through libipsec_ims_shr) and by the tunnel to the carrier's gateway (charon, tunnel mode).
   volte_stack makes its policies with one template. Stock's ipsec_mon makes the incoming ones two-layer; the outgoing
   ones it leaves, because on stock their packets go out through the IMS interface and come back through the ccmni
   driver's forward mode into the tunnel. This modem driver has no forward mode, so here every such policy, in each
   direction, is given the tunnel's template as its second layer: SIP's transport SA, then the tunnel's SA.
   A policy is changed in place (XFRM_MSG_UPDPOLICY with its own selector, user included, and attributes), so that
   volte_stack's own delete still removes it. Policies made before the tunnel's are joined when the tunnel's appears;
   when the tunnel's goes (a move to the mobile network, Wi-Fi lost) they get their own template back, and a new
   tunnel takes them over.
   Runs as a child of ims-run (ipsec_join) when IMS_IPSEC_JOIN is set; it logs each join, never an address. */
#define _GNU_SOURCE
#include <errno.h>
#include <netinet/in.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#include "ipsec-join.h"

#define BUF 65536

/* the tunnel's template for each direction (in, out, fwd), from a policy with one tunnel-mode template */
static struct tunnel { bool have; struct xfrm_selector sel; struct xfrm_user_tmpl tmpl; } tunnels[XFRM_POLICY_MAX];
/* the last tunnel deleted in each direction: policies still joined to it are taken out */
static struct xfrm_user_tmpl gone[XFRM_POLICY_MAX];
static bool gone_have[XFRM_POLICY_MAX];

static int bits_match(const xfrm_address_t *a, const xfrm_address_t *prefix, int len) {
    const unsigned char *x = (const unsigned char *)a, *p = (const unsigned char *)prefix;
    int bytes = len / 8, rest = len % 8;
    if (memcmp(x, p, bytes)) return 0;
    return !rest || !((x[bytes] ^ p[bytes]) & (0xff << (8 - rest)));
}

/* whether the tunnel's selector holds the SIP policy's addresses (its prefix lengths; ::/0 holds everything) */
int ipsec_join_covers(const struct xfrm_selector *tunnel, const struct xfrm_selector *sip) {
    if (tunnel->family != sip->family) return 0;
    if (sip->prefixlen_s < tunnel->prefixlen_s || sip->prefixlen_d < tunnel->prefixlen_d) return 0;
    return bits_match(&sip->saddr, &tunnel->saddr, tunnel->prefixlen_s) &&
           bits_match(&sip->daddr, &tunnel->daddr, tunnel->prefixlen_d);
}

static struct rtattr *next_attr(struct rtattr *a, int *left) {
    int n = RTA_ALIGN(a->rta_len);
    *left -= n;
    return (struct rtattr *)((char *)a + n);
}

/* builds in out the update for a SIP policy (in: its NEWPOLICY message): its info and attributes, with the templates
   its own transport one and, while TUNNEL_TMPL is given and TUNNEL_SEL holds the policy's addresses, the tunnel's.
   A policy already joined to another tunnel is joined to this one; joined to GONE (a tunnel deleted; NULL: none) and to
   no tunnel now, it gets its own template back, so that SIP goes on outside after a move to the mobile network.
   Returns the length, 0 if the policy is to stay as it is. */
size_t ipsec_join_update(const struct nlmsghdr *in, const struct xfrm_user_tmpl *tunnel_tmpl,
                         const struct xfrm_selector *tunnel_sel, const struct xfrm_user_tmpl *gone,
                         char *out, size_t size, unsigned seq) {
    const struct xfrm_userpolicy_info *p = NLMSG_DATA(in);
    int left = (int)in->nlmsg_len - NLMSG_SPACE(sizeof *p);
    const struct xfrm_user_tmpl *own = NULL;
    int tmpls = 0;
    if (left < 0) return 0;
    for (struct rtattr *a = (struct rtattr *)((char *)p + NLMSG_ALIGN(sizeof *p)); RTA_OK(a, left); a = next_attr(a, &left))
        if (a->rta_type == XFRMA_TMPL) {
            tmpls = (int)(RTA_PAYLOAD(a) / sizeof(struct xfrm_user_tmpl));
            own = RTA_DATA(a);
        }
    if (tmpls < 1 || tmpls > 2 || own->mode != XFRM_MODE_TRANSPORT || own->id.proto != IPPROTO_ESP) return 0;
    const struct xfrm_user_tmpl *outer = tmpls == 2 ? own + 1 : NULL;
    if (outer && (outer->mode != XFRM_MODE_TUNNEL || outer->id.proto != IPPROTO_ESP)) return 0;
    bool inside = tunnel_tmpl && ipsec_join_covers(tunnel_sel, &p->sel);
    int want;   /* templates the policy is to have */
    if (inside)
        want = outer && !memcmp(outer, tunnel_tmpl, sizeof *outer) ? 0 : 2;
    else
        want = outer && gone && !memcmp(outer, gone, sizeof *outer) ? 1 : 0;
    if (!want) return 0;
    size_t need = NLMSG_SPACE(sizeof *p) + in->nlmsg_len + RTA_SPACE(2 * sizeof *own);
    if (need > size) return 0;
    memset(out, 0, need);
    struct nlmsghdr *h = (struct nlmsghdr *)out;
    h->nlmsg_type = XFRM_MSG_UPDPOLICY;
    h->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
    h->nlmsg_seq = seq;
    memcpy(NLMSG_DATA(h), p, sizeof *p);
    size_t len = NLMSG_SPACE(sizeof *p);
    left = (int)in->nlmsg_len - NLMSG_SPACE(sizeof *p);
    for (struct rtattr *a = (struct rtattr *)((char *)p + NLMSG_ALIGN(sizeof *p)); RTA_OK(a, left); a = next_attr(a, &left)) {
        if (a->rta_type == XFRMA_TMPL) continue;    /* the other attributes (mark, type, context, if_id) as they are */
        memcpy(out + len, a, a->rta_len);
        len += RTA_ALIGN(a->rta_len);
    }
    struct rtattr *t = (struct rtattr *)(out + len);
    t->rta_type = XFRMA_TMPL;
    t->rta_len = RTA_LENGTH(want * sizeof *own);
    memcpy(RTA_DATA(t), own, sizeof *own);
    if (want == 2) memcpy((char *)RTA_DATA(t) + sizeof *own, tunnel_tmpl, sizeof *own);
    len += RTA_SPACE(want * sizeof *own);
    h->nlmsg_len = (unsigned)len;
    return len;
}

/* a policy with one tunnel-mode template, remembered as its direction's tunnel. Returns 0 if it is not one, 1 if it
   is the one already known, 2 if it is new or changed. */
int ipsec_join_tunnel(const struct nlmsghdr *in) {
    const struct xfrm_userpolicy_info *p = NLMSG_DATA(in);
    int left = (int)in->nlmsg_len - NLMSG_SPACE(sizeof *p);
    if (left < 0 || p->dir >= XFRM_POLICY_MAX) return 0;
    for (struct rtattr *a = (struct rtattr *)((char *)p + NLMSG_ALIGN(sizeof *p)); RTA_OK(a, left); a = next_attr(a, &left))
        if (a->rta_type == XFRMA_TMPL && RTA_PAYLOAD(a) == sizeof(struct xfrm_user_tmpl)) {
            const struct xfrm_user_tmpl *t = RTA_DATA(a);
            if (t->mode != XFRM_MODE_TUNNEL || t->id.proto != IPPROTO_ESP) return 0;
            struct tunnel now;
            memset(&now, 0, sizeof now);   /* compared whole, padding included */
            now.have = true; now.sel = p->sel; now.tmpl = *t;
            if (!memcmp(&tunnels[p->dir], &now, sizeof now)) return 1;
            tunnels[p->dir] = now;
            return 2;
        }
    return 0;
}

static void dump(int s, unsigned seq) {
    struct { struct nlmsghdr h; struct xfrm_userpolicy_id id; } r = { 0 };
    r.h.nlmsg_len = sizeof r;
    r.h.nlmsg_type = XFRM_MSG_GETPOLICY;
    r.h.nlmsg_flags = NLM_F_REQUEST | NLM_F_DUMP;
    r.h.nlmsg_seq = seq;
    if (send(s, &r, sizeof r, 0) < 0) perror("ipsec-join: policy dump");
}

static const char *dir_name(int d) { return d == XFRM_POLICY_IN ? "in" : d == XFRM_POLICY_OUT ? "out" : "fwd"; }

void ipsec_join(void) {
    static char buf[BUF], out[BUF];
    struct sockaddr_nl a = { .nl_family = AF_NETLINK, .nl_groups = 1u << (XFRMNLGRP_POLICY - 1) };
    unsigned seq = 1;
    int s = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_XFRM);
    if (s < 0 || bind(s, (struct sockaddr *)&a, sizeof a)) { perror("ipsec-join: netlink"); return; }
    int big = 1 << 20;
    setsockopt(s, SOL_SOCKET, SO_RCVBUF, &big, sizeof big);
    dump(s, seq++);
    for (;;) {
        ssize_t r = recv(s, buf, sizeof buf, 0);
        if (r < 0) {
            if (errno == ENOBUFS) { dump(s, seq++); continue; }   /* events lost: look at every policy again */
            if (errno == EINTR) continue;
            perror("ipsec-join: receive");
            return;
        }
        bool look_again = false;
        int left = (int)r;
        for (struct nlmsghdr *h = (struct nlmsghdr *)buf; NLMSG_OK(h, left); h = NLMSG_NEXT(h, left)) {
            if (h->nlmsg_type == NLMSG_ERROR) {
                const struct nlmsgerr *e = NLMSG_DATA(h);
                if (e->error) fprintf(stderr, "ipsec-join: a join was refused: %s\n", strerror(-e->error));
                continue;
            }
            if (h->nlmsg_type == XFRM_MSG_FLUSHPOLICY) { memset(tunnels, 0, sizeof tunnels); continue; }
            if (h->nlmsg_type == XFRM_MSG_DELPOLICY) {   /* the tunnel's gone: what was joined to it gets out again */
                const struct xfrm_userpolicy_id *id = NLMSG_DATA(h);
                int al = (int)h->nlmsg_len - NLMSG_SPACE(sizeof *id);
                if (al < 0 || id->dir >= XFRM_POLICY_MAX) continue;
                const struct xfrm_selector *sel = &id->sel;   /* deleted by index: the selector is in XFRMA_POLICY */
                for (struct rtattr *x = (struct rtattr *)((char *)id + NLMSG_ALIGN(sizeof *id)); RTA_OK(x, al); x = next_attr(x, &al))
                    if (x->rta_type == XFRMA_POLICY && RTA_PAYLOAD(x) >= sizeof(struct xfrm_userpolicy_info))
                        sel = &((const struct xfrm_userpolicy_info *)RTA_DATA(x))->sel;
                if (tunnels[id->dir].have && !memcmp(sel, &tunnels[id->dir].sel, sizeof *sel)) {
                    gone[id->dir] = tunnels[id->dir].tmpl;
                    gone_have[id->dir] = true;
                    memset(&tunnels[id->dir], 0, sizeof tunnels[id->dir]);
                    look_again = true;
                }
                continue;
            }
            if (h->nlmsg_type != XFRM_MSG_NEWPOLICY && h->nlmsg_type != XFRM_MSG_UPDPOLICY) continue;
            const struct xfrm_userpolicy_info *p = NLMSG_DATA(h);
            if (h->nlmsg_len < NLMSG_SPACE(sizeof *p) || p->dir >= XFRM_POLICY_MAX) continue;
            int tunnel = ipsec_join_tunnel(h);
            if (tunnel) { look_again |= tunnel == 2; continue; }
            const struct tunnel *now = &tunnels[p->dir];
            size_t n = ipsec_join_update(h, now->have ? &now->tmpl : NULL, &now->sel,
                                         gone_have[p->dir] ? &gone[p->dir] : NULL, out, sizeof out, seq++);
            if (n && send(s, out, n, 0) == (ssize_t)n) {
                printf("ipsec-join: SIP policy (%s) %s\n", dir_name(p->dir), now->have ? "put inside the tunnel" : "out of the tunnel gone");
                fflush(stdout);
            } else if (n) perror("ipsec-join: update");
        }
        if (look_again) dump(s, seq++);   /* SIP policies made before a new tunnel, or joined to one gone */
    }
}
