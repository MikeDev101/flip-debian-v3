/* Caller location for North American numbers (+1), offline (QoL Q4).
 * Data: nanp.bin generated from libphonenumber geocoding (Apache 2.0), memory-mapped, no resident RAM.
 *   nanp_db *db = nanp_open("/usr/share/flip/nanp.bin");
 *   const char *where = nanp_lookup(db, "+1 212 555 0100");   // "New York, NY" or NULL
 * Longest prefix wins (NPA-NXX city, else NPA region). Non-NANP or malformed numbers -> NULL. */
#ifndef FLIP_NANP_H
#define FLIP_NANP_H
typedef struct nanp_db nanp_db;
nanp_db *nanp_open(const char *path);
void nanp_close(nanp_db *db);
const char *nanp_lookup(const nanp_db *db, const char *number);
#endif
