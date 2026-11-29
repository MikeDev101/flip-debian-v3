/* The modem's own per-APN retry count and back-off (tools/telephony/mobile-data).
 *
 * After refusals the modem's data manager answers further activations of that APN locally ("CAUSE: FFFF"); the
 * request never reaches the network. Stock clears it at the start of each setup sequence:
 * MtkRetryManager.configureRetry -> MtkRIL.resetMdDataRetryCount(apn) -> IMtkRadioEx request 2063 -> RFX 53015
 * RESET_MD_DATA_RETRY_COUNT (in: RfxStringData, the APN; out: RfxVoidData) -> RmcDcCommonReqHandler::
 * requestResetMdDataRetryCount -> AT+EDRETRY=1,"<apn>". Raw AT through this adapter is refused by the vendor's
 * command path ("ERROR RIL 2"), so the typed request is used, as for 53014.
 *
 *     AT+FLIPDATARESET="<apn>"     OK, or the RIL's error
 *
 * The modem's own reset indication, URC 3059 (RFX 53035 MD_DATA_RETRY_COUNT_RESET, no data; MtkDcTracker
 * EVENT_MD_DATA_RETRY_COUNT_RESET: "set permanentFailed as false"), is published by rewriting
 * <socket>.data-retry-reset, which the mobile-data supervisor watches. */
#include "../../tools/platform/atomic-file/flip_write_file.h"

static char data_retry_path[160];

static int data_retry_reset(const char *quoted, struct request *r)
{
    size_t n = strlen(quoted);
    if (n < 3 || n > 101 || quoted[0] != '"' || quoted[n - 1] != '"') return -1;
    for (size_t i = 1; i + 1 < n; i++)
        if (quoted[i] <= ' ' || quoted[i] > '~' || quoted[i] == '"' || quoted[i] == '\\') return -1;
    snprintf(r->command, sizeof r->command, "%.*s", (int)(n - 2), quoted + 1);
    ril->request(53015, r->command, sizeof(char *), r, 0);      /* stock dispatchString form */
    return wait_response(r, 70);
}

/* The marker exists from the adapter's start (generation 0), so its reader watches the file itself and never /run,
 * where other files are replaced many times a second (flip-mobiled). An existing marker is kept. */
static void data_retry_marker_init(void)
{
    if (access(data_retry_path, F_OK) && errno == ENOENT &&
        flip_write_file(data_retry_path, "0\n", 2, 0644) == FLIP_WRITE_FAILED)
        event("ERROR data retry reset marker not made");
}

static void data_retry_count_reset(void)
{
    static unsigned long generation;
    char text[32];
    int n = snprintf(text, sizeof text, "%lu\n", ++generation);
    if (flip_write_file(data_retry_path, text, (size_t)n, 0644) == FLIP_WRITE_FAILED)
        event("ERROR data retry reset not published");
    else event("+FLIPDATA: modem data retry count reset");
}
