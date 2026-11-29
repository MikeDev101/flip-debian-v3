/* flip-wifi-sar [-i IFACE] normal|head|head-data
 * flip-wifi-sar [-i IFACE] auto STATUS EARPIECE DATALINK   (stock property values; prints the profile applied)
 * One-shot, no daemon: call it from the existing Wi-Fi / call-audio / data events when an input changes. */
#include "wifi_sar.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
	const char *iface = "wlan0";
	int a = 1;
	if (a + 1 < argc && !strcmp(argv[a], "-i")) { iface = argv[a + 1]; a += 2; }
	int p;
	if (a < argc && !strcmp(argv[a], "auto") && a + 3 < argc)
		p = wifi_sar_decide(atoi(argv[a + 1]), atoi(argv[a + 2]), atoi(argv[a + 3]));
	else if (a + 1 == argc && (p = wifi_sar_parse(argv[a])) >= 0)
		;
	else {
		fprintf(stderr, "usage: flip-wifi-sar [-i IFACE] normal|head|head-data | auto STATUS EARPIECE DATALINK\n");
		return 2;
	}
	if (p == WIFI_SAR_NONE) { puts("none"); return 0; }
	if (wifi_sar_apply(iface, p, NULL)) { fprintf(stderr, "%s set_txpower %s: %s\n", iface, wifi_sar_name(p), strerror(errno)); return 1; }
	puts(wifi_sar_name(p));
	return 0;
}
