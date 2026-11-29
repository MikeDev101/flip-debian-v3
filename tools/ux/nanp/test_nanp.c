#include "nanp.h"
#include <stdio.h>
#include <string.h>
static int fails, checks;
#define EQ(a, b) do { const char *x = (a); checks++; if (!x || strcmp(x, (b))) { fails++; fprintf(stderr, "%d: got %s want %s\n", __LINE__, x ? x : "NULL", (b)); } } while (0)
#define NUL(a) do { checks++; if ((a)) { fails++; fprintf(stderr, "%d: expected NULL\n", __LINE__); } } while (0)
int main(void)
{
	nanp_db *db = nanp_open("nanp.bin");
	checks++; if (!db) { fprintf(stderr, "open failed\n"); return 1; }
	EQ(nanp_lookup(db, "+1 (212) 555-0100"), "New York, NY");
	EQ(nanp_lookup(db, "2125550100"), "New York, NY");
	EQ(nanp_lookup(db, "1-907-555-0100"), "Alaska");
	EQ(nanp_lookup(db, "+1 416 555 0100"), "Ontario");
	EQ(nanp_lookup(db, "212-555-0100,1234"), "New York, NY");
	NUL(nanp_lookup(db, "+44 20 7946 0000"));
	NUL(nanp_lookup(db, "5550100"));
	NUL(nanp_lookup(db, "1112345678"));
	NUL(nanp_lookup(db, ""));
	NUL(nanp_lookup(NULL, "2125550100"));
	NUL(nanp_open("/nonexistent"));
	nanp_close(db);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
