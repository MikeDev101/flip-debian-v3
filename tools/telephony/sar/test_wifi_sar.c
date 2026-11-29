#define _DEFAULT_SOURCE
#include "wifi_sar.h"

#include <errno.h>
#include <net/if.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <linux/wireless.h>

#include "stock_priv_table.h"

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)

static const struct iw_priv_args *table = stock_priv_table;
static int table_n = sizeof stock_priv_table / sizeof *stock_priv_table, small_buffer;
static unsigned long last_req;
static int32_t last_ints[8];
static int last_len, last_flags, calls;
static char last_if[IFNAMSIZ];

static int mock(int fd, unsigned long req, void *arg)
{
	(void)fd;
	struct iwreq *w = arg;
	calls++;
	if (strcmp(w->ifr_name, "wlan0")) { errno = ENODEV; return -1; }
	if (req == SIOCGIWPRIV) {
		if (w->u.data.length < table_n || small_buffer) { small_buffer = 0; w->u.data.length = (uint16_t)table_n; errno = E2BIG; return -1; }
		memcpy(w->u.data.pointer, table, (size_t)table_n * sizeof *table);
		w->u.data.length = (uint16_t)table_n;
		return 0;
	}
	last_req = req;
	strcpy(last_if, w->ifr_name);
	last_len = w->u.data.length;
	last_flags = w->u.data.flags;
	memcpy(last_ints, w->u.data.pointer, (size_t)last_len * sizeof(int32_t));
	return 0;
}

int main(void)
{
	/* decision table = sar_wifi.rc */
	CHECK(wifi_sar_decide(1, 0, 0) == WIFI_SAR_NORMAL && wifi_sar_decide(3, 0, 1) == WIFI_SAR_NORMAL);
	CHECK(wifi_sar_decide(1, 1, 0) == WIFI_SAR_HEAD && wifi_sar_decide(3, 1, 0) == WIFI_SAR_HEAD);
	CHECK(wifi_sar_decide(1, 1, 1) == WIFI_SAR_HEAD_DATA && wifi_sar_decide(3, 1, 1) == WIFI_SAR_HEAD_DATA);
	CHECK(wifi_sar_decide(4, 1, 1) == WIFI_SAR_NONE && wifi_sar_decide(0, 1, 0) == WIFI_SAR_NONE);
	CHECK(wifi_sar_parse("head-data") == WIFI_SAR_HEAD_DATA && wifi_sar_parse("x") == -1);

	/* exact stock ioctl: real 0x8BEC, flags = subcmd 0x19, ints as iwpriv_system args */
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_NORMAL, mock) == 0);
	CHECK(last_req == 0x8BEC && last_flags == 0x19 && last_len == 2 && last_ints[0] == 4 && last_ints[1] == 0);
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == 0);
	CHECK(last_len == 3 && last_ints[0] == 2 && last_ints[1] == 0 && last_ints[2] == 37);
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD_DATA, mock) == 0);
	CHECK(last_len == 3 && last_ints[2] == 31 && !strcmp(last_if, "wlan0"));
	/* E2BIG growth like iwpriv */
	small_buffer = 1;
	calls = 0;
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == 0 && calls == 3);
	/* errors */
	errno = 0;
	CHECK(wifi_sar_apply("wlan1", WIFI_SAR_HEAD, mock) == -1 && errno == ENODEV);
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_NONE, mock) == -1 && errno == EINVAL);
	CHECK(wifi_sar_apply("a-very-long-interface-name", WIFI_SAR_HEAD, mock) == -1 && errno == EINVAL);
	struct iw_priv_args no_tx[] = {{0x8bf1, 0x27d0, 0x27d0, "driver"}};
	table = no_tx;
	table_n = 1;
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == -1 && errno == EOPNOTSUPP);
	struct iw_priv_args orphan[] = {{0x0019, 0x4004, 0, "set_txpower"}}; /* sub-ioctl without its real ioctl */
	table = orphan;
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == -1 && errno == EOPNOTSUPP);
	struct iw_priv_args two_ints[] = {{0x8bec, 0x4002, 0, ""}, {0x0019, 0x4002, 0, "set_txpower"}}; /* too few slots */
	table = two_ints;
	table_n = 2;
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == -1 && errno == EOPNOTSUPP);
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_NORMAL, mock) == 0 && last_req == 0x8bec && last_len == 2);
	struct iw_priv_args direct[] = {{0x8bfa, 0x4004, 0, "set_txpower"}}; /* real ioctl named directly */
	table = direct;
	table_n = 1;
	CHECK(wifi_sar_apply("wlan0", WIFI_SAR_HEAD, mock) == 0 && last_req == 0x8bfa && last_flags == 0);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
