/* Internet radio: a list of stations and the text it is kept in, shared by the saved stations' file and the station
 * directory's answers (flip-stations). No toolkit here: tested on the host (test_stations.c). */
#ifndef STATIONS_H
#define STATIONS_H
#include <stdbool.h>
#include <stddef.h>

#define STATIONS_MAX 100             /* in one list */
#define STATION_ADDRESS_MAX 500      /* bytes */
#define STATION_NAME_MAX 200

struct station { char *url, *name, *info; };         /* info: "France, 128 kbps", or "" */
struct stations { struct station *items; unsigned count; };

/* One station a line, "address TAB name TAB info"; name and info may be missing (the name is then the address without
 * its scheme). A line whose address is none, or one already in the list, is left out. */
void stations_parse(struct stations *list, const char *text, size_t length);
char *stations_text(const struct stations *list);      /* caller frees; NULL: no memory */
void stations_free(struct stations *list);
int stations_find(const struct stations *list, const char *url);      /* index or -1 */
/* Adds a station at the end, or gives the one at that address this name (and info, unless NULL). false: the address is
 * none, the list is full, or no memory; nothing changed. */
bool stations_put(struct stations *list, const char *url, const char *name, const char *info);
void stations_remove(struct stations *list, unsigned index);
/* The address in what was typed or pasted: spaces around it go, "http://" is put before one without a scheme. false:
 * not an http or https address. */
bool station_address(char *out, size_t size, const char *typed);
const char *station_short(const char *url);           /* without its scheme, to be shown */
#endif
