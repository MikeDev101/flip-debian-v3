/* Emergency numbers and the emergency dial request, from the stock RIL ABI
 * (docs/telephony/J-emergency-dial-abi.md). Dependency-free C99 for flip-rild; no allocation, no I/O.
 *   URC 1052 EMERGENCY_NUMBER_LIST -> ecc_list_update()   (caller serialises access)
 *   dial "<number>"                 -> ecc_match() -> ecc_request() -> ril->request(151, &req, sizeof req, ...)
 * A number that does not match is dialled the normal way. */
#ifndef FLIP_ECC_H
#define FLIP_ECC_H
#include <stddef.h>
#include <stdint.h>

#define ECC_MAX 128
#define ECC_NUMBER_MAX 16      /* digits, without the terminator */
#define ECC_REQUEST 151        /* RIL_REQUEST_EMERGENCY_DIAL */
#define ECC_LIST_URC 1052      /* RIL_UNSOL_EMERGENCY_NUMBER_LIST */

/* Native URC entry as the RIL hands it out (24 bytes on the phone). */
struct ecc_ril_entry {
	const char *number, *mcc, *mnc;
	uint32_t categories;
	uintptr_t unused;
	uint32_t sources;          /* 1 network, 2 SIM, 4 modem config, 8 default */
};
/* Native request 151 payload (16 bytes on the phone) and its RIL_Dial (12 bytes). */
struct ecc_dial { const char *address; int clir; void *uus; };
struct ecc_request_data { struct ecc_dial *dial; int category; int routing; uint8_t testing; };
#if defined(__arm__)
_Static_assert(sizeof(struct ecc_ril_entry) == 24 && sizeof(struct ecc_dial) == 12 &&
	       sizeof(struct ecc_request_data) == 16, "stock ARM32 emergency ABI");
#endif

#define ECC_EXTRA_MAX 32
typedef struct {
	int count;                 /* -1 = no list received yet */
	struct { char number[ECC_NUMBER_MAX + 1]; uint32_t categories, sources; } entry[ECC_MAX];
	int extra_count;           /* numbers from the RIL's own property list (ril.ecclist), see ecc_extra_update */
	char extra[ECC_EXTRA_MAX][ECC_NUMBER_MAX + 1];
} ecc_list;

void ecc_list_init(ecc_list *list);
/* Replace the list from a URC payload. 0 ok; -1 malformed (the previous list is kept). */
int ecc_list_update(ecc_list *list, const void *data, size_t size);
/* The stock RIL always publishes its carrier/network additions (e.g. "*911,#911") in the property
 * ril.ecclist<slot>, but emits URC 1052 only after a framework client has connected
 * (docs/telephony/M-emergency-routing-audit.md). Feed the property text here; it is used while no URC list
 * exists. Replaces the previous extras; malformed items are skipped. */
void ecc_extra_update(ecc_list *list, const char *comma_separated);
/* Dialled text -> canonical digits (separators " -().", a trailing ';' dropped). 0 ok, -1 not a phone number. */
int ecc_normalize(const char *dialled, char out[ECC_NUMBER_MAX + 1]);
/* 1 = emergency candidate (category filled, 0 = unspecified), 0 = not. The 3GPP
 * defaults always remain: 911, 112; also 000, 08, 110, 118, 119, 999 without a SIM.
 * URC additions retain their categories; property extras apply without a list. */
int ecc_match(const ecc_list *list, const char *dialled, int sim_present, uint32_t *category);
/* Fill the request payload. number must stay valid until the RIL answers. Routing is UNKNOWN (0), as the
 * Android 11 framework sends it: the RIL then applies its own table (RtcEccNumberController::
 * getEmergencyCallRouting): a "Condition 2" number with a ready SIM goes out as a normal call, everything else
 * as an emergency call; category 0 lets the RIL fill in the category from the same table. */
void ecc_request(struct ecc_request_data *request, struct ecc_dial *dial, const char *number, uint32_t category);
#endif
