/* Host tests of the station list (stations.c):
 *   cc -std=gnu11 -g -fsanitize=address,undefined -Wall -Wextra -Werror test_stations.c stations.c && ./a.out */
#include "stations.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int checks, failures;
#define CHECK(condition) do { checks++; if (!(condition)) { failures++; printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #condition); } } while (0)

static bool address(const char *typed, const char *wanted)
{
    char out[STATION_ADDRESS_MAX + 1]; bool ok = station_address(out, sizeof out, typed);
    return wanted ? ok && !strcmp(out, wanted) : !ok;
}
static void test_addresses(void)
{
    CHECK(address("http://a.example/live", "http://a.example/live"));
    CHECK(address("  a.example:8000/live \n", "http://a.example:8000/live"));
    CHECK(address("Https://A.example/Live", "https://A.example/Live"));
    CHECK(address("", NULL)); CHECK(address("   ", NULL)); CHECK(address("http://", NULL)); CHECK(address("http:///x", NULL)); CHECK(address(".", NULL)); CHECK(address("[::1]:8000/x", "http://[::1]:8000/x"));
    CHECK(address("ftp://a.example/x", NULL)); CHECK(address("file:///etc/passwd", NULL)); CHECK(address("/etc/passwd", NULL));
    CHECK(address("two words", NULL)); CHECK(address("a.example/\x01", "http://a.example/")); CHECK(address("a\tb.example", NULL));
    char longest[STATION_ADDRESS_MAX + 20]; memset(longest, 'a', sizeof longest); longest[sizeof longest - 1] = 0;
    CHECK(address(longest, NULL));
    CHECK(!strcmp(station_short("https://a.example/x"), "a.example/x"));
}
static void test_lists(void)
{
    static const char TEXT[] = "http://a.example/1\tOne\tFrance, 128 kbps\nnot an address\tX\t\nhttps://b.example/2\n\n"
                               "http://a.example/1\tTwice\t\nhttp://c.example/3\t  Three\x01 \textra\tfourth\nhttp://d.example/4\tFour";
    struct stations l; stations_parse(&l, TEXT, sizeof TEXT - 1);
    CHECK(l.count == 4);
    CHECK(!strcmp(l.items[0].name, "One") && !strcmp(l.items[0].info, "France, 128 kbps"));
    CHECK(!strcmp(l.items[1].name, "b.example/2") && !l.items[1].info[0]);
    CHECK(!strcmp(l.items[2].name, "Three") && !strcmp(l.items[2].info, "extra"));
    CHECK(!strcmp(l.items[3].name, "Four"));
    CHECK(stations_find(&l, "https://b.example/2") == 1 && stations_find(&l, "https://b.example/") == -1 && stations_find(&l, NULL) == -1);
    /* what is written is what is read */
    char *text = stations_text(&l); struct stations again; stations_parse(&again, text, strlen(text));
    char *second = stations_text(&again); CHECK(text && second && !strcmp(text, second)); free(text); free(second); stations_free(&again);
    /* a new name keeps the info and the place; a tab or a newline never reaches the file */
    CHECK(stations_put(&l, "http://a.example/1", "New\tname\n", NULL) && l.count == 4);
    CHECK(!strcmp(l.items[0].name, "New name") && !strcmp(l.items[0].info, "France, 128 kbps"));
    CHECK(stations_put(&l, "http://a.example/1", "", NULL) && !strcmp(l.items[0].name, "a.example/1"));
    CHECK(!stations_put(&l, "a.example", "No scheme", NULL) && !stations_put(&l, "http://a b/", "Space", NULL) && l.count == 4);
    stations_remove(&l, 9); CHECK(l.count == 4);
    stations_remove(&l, 0); CHECK(l.count == 3 && !strcmp(l.items[0].url, "https://b.example/2"));
    stations_remove(&l, 2); stations_remove(&l, 0); stations_remove(&l, 0); CHECK(l.count == 0);
    stations_free(&l);
}
static void test_bounds(void)
{
    struct stations l = {NULL, 0}; char url[64], name[STATION_NAME_MAX * 2 + 2];
    for (unsigned i = 0; i < STATIONS_MAX; i++) { snprintf(url, sizeof url, "http://s.example/%u", i); CHECK(stations_put(&l, url, "S", "")); }
    CHECK(!stations_put(&l, "http://s.example/more", "S", "") && l.count == STATIONS_MAX);
    CHECK(stations_put(&l, "http://s.example/5", "Renamed", NULL));               /* a full list can still be edited */
    for (unsigned i = 0; i + 1 < sizeof name; i += 2) { name[i] = '\xc3'; name[i + 1] = '\xa9'; }
    memmove(name + 1, name, sizeof name - 2); name[0] = 'x'; name[sizeof name - 1] = 0;
    CHECK(stations_put(&l, "http://s.example/6", name, NULL));
    size_t length = strlen(l.items[6].name);
    CHECK(length == STATION_NAME_MAX - 1 && (unsigned char)l.items[6].name[length - 1] == 0xa9);     /* cut between characters */
    stations_free(&l); stations_parse(&l, "", 0); CHECK(l.count == 0); stations_free(&l);
}
int main(void)
{
    test_addresses(); test_lists(); test_bounds();
    printf("stations: %d checks, %d failed\n", checks, failures);
    return failures != 0;
}
