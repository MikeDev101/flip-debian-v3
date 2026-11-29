/* Where a number is from, for callers that are not contacts. Stock's dialer shows the offline geocoder's description
 * under such a number (GcsDialer: PhoneNumberOfflineGeocoder, getGeoDescription). The data here is the same
 * libphonenumber table for +1 numbers (tools/ux/nanp: 379 KB, mapped, no resident RAM); other countries have none
 * yet and get no line. A number without a country code is read as North American only while the serving network
 * is one (elsewhere ten national digits are somebody else's numbering plan). */
#include "flipui.h"
#include "nanp.h"

#include <stdlib.h>

/* Mobile country codes of the North American Numbering Plan (ITU E.212): Canada, the United States, Puerto Rico,
 * the US Virgin Islands, Jamaica, Barbados, Antigua, Cayman, the British Virgin Islands, Bermuda, Grenada,
 * Montserrat, St Kitts, St Lucia, St Vincent, the Bahamas, Anguilla, Dominica, the Dominican Republic, Trinidad,
 * Turks and Caicos, the Northern Marianas, Guam, American Samoa. */
static bool north_american(int mcc)
{
	static const short plan[] = {302, 310, 311, 312, 313, 314, 315, 316, 330, 332, 338, 342, 344, 346, 348, 350, 352,
	                             354, 356, 358, 360, 364, 365, 366, 370, 374, 376, 534, 535, 544};
	for (unsigned i = 0; i < sizeof plan / sizeof plan[0]; i++) if (plan[i] == mcc) return true;
	return false;
}

const char *caller_place(const char *number)
{
	static nanp_db *db;
	static bool tried;
	if (!number || !number[0]) return NULL;
	if (number[0] != '+' && !north_american(plat_serving_mcc())) return NULL;
	if (!tried) {
		const char *path = getenv("FLIP_NANP_DB");
		db = nanp_open(path && path[0] ? path : "/usr/share/flip/nanp.bin");
		tried = true;                                  /* a missing table is not asked for again: no line, no error */
	}
	return nanp_lookup(db, number);
}
