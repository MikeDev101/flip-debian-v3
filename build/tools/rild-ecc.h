/* Emergency calls: the stock RIL's own emergency number list (URC 1052) decides,
 * and a matching dial goes through RIL_REQUEST_EMERGENCY_DIAL (151) so the modem runs the
 * emergency procedure (works without SIM/registration, callback mode, positioning).
 * Routing is sent as UNKNOWN: the RIL's own table then routes "Condition 2" numbers as
 * normal calls when a SIM is ready, exactly as on stock.
 * ABI and rules: docs/telephony/J-emergency-dial-abi.md. Single translation unit build. */
#include "../../tools/telephony/emergency/ecc.h"
#include "../../tools/telephony/emergency/ecc.c"
static ecc_list ecc_numbers = {.count = -1};

/* This RIL emits URC 1052 only after a framework client connection has been reported to it
 * (RtcEccNumberController::mIsFwkReady); its carrier/network additions are always in the
 * property it maintains itself. Caller holds mutex. */
static void ecc_property(ecc_list *list)
{
#ifdef FLIP_RILD_HOST_TEST
    ecc_extra_update(list, getenv("FLIP_TEST_ECCLIST"));
#else
    extern int __system_property_get(const char *, char *);
    char value[96] = "";
    ecc_extra_update(list, __system_property_get("ril.ecclist", value) > 0 ? value : NULL);
#endif
}
static void ecc_refresh_extras(void)
{
    if (ecc_numbers.count > 0) return;
    ecc_property(&ecc_numbers);
}
