/* Test-only build of flip-rild (with -DFLIP_RILD_HOST_TEST): every request that reaches the fake RIL is first
 * appended to $FLIP_TEST_RIL_RECORD as one line "<code> <what it would send>", so a test can prove what did and
 * did not reach the vendor library, and compare the adapter without the guard (FLIP_DIAL_GUARD_TEST_UNGUARDED)
 * with the adapter as shipped, request by request.
 * The fake RIL's tables name their entry "fake_request" without calling it; the function-like macro below renames
 * every call and the definition of the adapter's own fake_request to guard_record_adapter_request, so the tables
 * point at the recorder defined here, which records and then hands the request on. The fake's own re-entries
 * (completing a held SIM read, flip-rild.c AT+TESTSIMREADREPLY) call it directly and are not recorded: they finish
 * a request already recorded when the adapter sent it.
 *   cc -DFLIP_RILD_HOST_TEST -pthread -I <tree>/build/tools guard_record.c <the usual helper sources> */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static void fake_request(int code, void *data, size_t size, void *token, int slot);
#define fake_request(code, data, size, token, slot) guard_record_adapter_request(code, data, size, token, slot)
#include "flip-rild.c"
#undef fake_request

static void fake_request(int code, void *data, size_t size, void *token, int slot)
{
	const char *path = getenv("FLIP_TEST_RIL_RECORD");
	if (path) {
		char line[1400]; const char *detail = "";
		char number[32] = "";
		char *const *strings = data;
		if ((code == 60 || code == 25) && data && size >= sizeof(char *)) detail = strings[code == 25 && size >= 2 * sizeof(char *) ? 1 : 0];
		else if (code == 29 && data) detail = data;
		else if (code == ECC_REQUEST && data && size == sizeof(struct ecc_request_data)) {
			const struct ecc_request_data *e = data;
			detail = e->dial && e->dial->address ? e->dial->address : "";
		} else if ((code == 71 || code == 2084 || code == 2085) && data && size == sizeof(int)) {
			snprintf(number, sizeof number, "%d", *(const int *)data); detail = number;
		}
		int n = snprintf(line, sizeof line, "%d %s\n", code, detail ? detail : "(null)");
		int fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
		if (fd >= 0) { if (write(fd, line, (size_t)n) < 0) {} close(fd); }
	}
	guard_record_adapter_request(code, data, size, token, slot);
}
