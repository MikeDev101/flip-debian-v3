/* ipsec-join.c: SIP's IPsec policies inside Wi-Fi calling's tunnel (see there) */
#ifndef IPSEC_JOIN_H
#define IPSEC_JOIN_H
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#include <linux/xfrm.h>
#include <stddef.h>

void ipsec_join(void);   /* the watch; returns only on a netlink failure */
/* for the host test */
int ipsec_join_covers(const struct xfrm_selector *tunnel, const struct xfrm_selector *sip);
int ipsec_join_tunnel(const struct nlmsghdr *policy);
size_t ipsec_join_update(const struct nlmsghdr *policy, const struct xfrm_user_tmpl *tunnel_tmpl,
                         const struct xfrm_selector *tunnel_sel, const struct xfrm_user_tmpl *gone,
                         char *out, size_t size, unsigned seq);
#endif
