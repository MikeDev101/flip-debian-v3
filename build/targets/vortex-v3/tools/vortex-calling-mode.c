/* vortex-calling-mode [ROOT]: the modem's Wi-Fi calling mode for the HD Calling options and the roaming state now
 * (tools/platform/calling/flip_calling.h), for vortex-ims calling-mode. ROOT: tests only. */
#include "../../../../tools/platform/calling/flip_calling.h"

int main(int argc, char **argv)
{
	char etc[256], device[256];
	const char *root = argc > 1 ? argv[1] : "";
	if (snprintf(etc, sizeof etc, "%s/etc/flip", root) >= (int)sizeof etc ||
	    snprintf(device, sizeof device, "%s/run/flip-device", root) >= (int)sizeof device) return 1;
	return printf("%d\n", flip_calling_mode_now(etc, device)) < 0;
}
