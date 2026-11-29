#define _DEFAULT_SOURCE
#include "wifi_sar.h"

#include <errno.h>
#include <net/if.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>
#include <linux/wireless.h>

static const int profiles[3][4] = {{4, 0}, {2, 0, 37}, {2, 0, 31}};
static const int counts[3] = {2, 3, 3};

enum wifi_sar_profile wifi_sar_decide(int status, int earpiece, int datalink)
{
	if (status != 1 && status != 3) return WIFI_SAR_NONE;
	if (!earpiece) return WIFI_SAR_NORMAL;
	return datalink ? WIFI_SAR_HEAD_DATA : WIFI_SAR_HEAD;
}

const char *wifi_sar_name(enum wifi_sar_profile p)
{
	return p == WIFI_SAR_NORMAL ? "normal" : p == WIFI_SAR_HEAD ? "head" : p == WIFI_SAR_HEAD_DATA ? "head-data" : "none";
}

int wifi_sar_parse(const char *s)
{
	if (!s) return -1;
	if (!strcmp(s, "normal")) return WIFI_SAR_NORMAL;
	if (!strcmp(s, "head")) return WIFI_SAR_HEAD;
	if (!strcmp(s, "head-data")) return WIFI_SAR_HEAD_DATA;
	return -1;
}

static int sys_ioctl(int fd, unsigned long req, void *arg) { return ioctl(fd, req, arg); }

static int priv_size(uint16_t args)
{
	static const int type_size[] = {0, 1, 1, 0, 4, 8, 16, 0}; /* NONE BYTE CHAR - INT FLOAT ADDR */
	return type_size[(args & IW_PRIV_TYPE_MASK) >> 12] * (args & IW_PRIV_SIZE_MASK);
}

int wifi_sar_apply(const char *iface, enum wifi_sar_profile p, wifi_sar_ioctl_fn io)
{
	if (p < WIFI_SAR_NORMAL || p > WIFI_SAR_HEAD_DATA || !iface || strlen(iface) >= IFNAMSIZ) { errno = EINVAL; return -1; }
	if (!io) io = sys_ioctl;
	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0) return -1;
	struct iw_priv_args *priv = NULL;
	int rc = -1, n = 64;
	struct iwreq wrq;
	for (;;) { /* SIOCGIWPRIV: grow on E2BIG like iwpriv */
		free(priv);
		priv = calloc((size_t)n, sizeof *priv);
		if (!priv) { errno = ENOMEM; goto out; }
		memset(&wrq, 0, sizeof wrq);
		strncpy(wrq.ifr_name, iface, IFNAMSIZ - 1);
		wrq.u.data.pointer = priv;
		wrq.u.data.length = (uint16_t)n;
		if (io(fd, SIOCGIWPRIV, &wrq) == 0) break;
		if (errno != E2BIG || n >= 1024) goto out;
		n = wrq.u.data.length > n ? wrq.u.data.length : n * 2;
	}
	int num = wrq.u.data.length, k = -1, subcmd = 0, sub = 0;
	for (int i = 0; i < num; i++)
		if (!strncmp(priv[i].name, "set_txpower", IFNAMSIZ)) { k = i; break; }
	if (k < 0) { errno = EOPNOTSUPP; goto out; }
	if (priv[k].cmd < SIOCDEVPRIVATE) { /* sub-ioctl: find the unnamed real ioctl with the same arg types */
		int j = -1;
		for (int i = 0; i < num; i++)
			if (priv[i].name[0] == 0 && priv[i].set_args == priv[k].set_args && priv[i].get_args == priv[k].get_args) {
				j = i;
				break;
			}
		if (j < 0) { errno = EOPNOTSUPP; goto out; }
		subcmd = (int)priv[k].cmd;
		sub = 1;
		k = j;
	}
	uint16_t sa = priv[k].set_args;
	if ((sa & IW_PRIV_TYPE_MASK) != IW_PRIV_TYPE_INT) { errno = EOPNOTSUPP; goto out; }
	int32_t buf[16] = {0};
	int count = counts[p], max = sa & IW_PRIV_SIZE_MASK;
	if (count > max) { errno = EOPNOTSUPP; goto out; } /* stock iwpriv would truncate; refuse instead */
	for (int i = 0; i < count; i++) buf[i] = profiles[p][i];
	memset(&wrq, 0, sizeof wrq);
	strncpy(wrq.ifr_name, iface, IFNAMSIZ - 1);
	int offset = sub ? (int)sizeof(uint32_t) : 0;
	if ((sa & IW_PRIV_SIZE_FIXED) && priv_size(sa) + offset <= IFNAMSIZ) { /* iwpriv case 1: inline */
		if (sub) wrq.u.mode = (uint32_t)subcmd;
		memcpy(wrq.u.name + offset, buf, (size_t)(IFNAMSIZ - offset));
	} else { /* iwpriv case 3: pointer, variable count, sub-ioctl in flags (this driver) */
		wrq.u.data.pointer = buf;
		wrq.u.data.length = (uint16_t)count;
		wrq.u.data.flags = (uint16_t)subcmd;
	}
	rc = io(fd, priv[k].cmd, &wrq);
out:
	free(priv);
	{
		int e = errno;
		close(fd);
		errno = e;
	}
	return rc;
}
