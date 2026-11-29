#include "ecc.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

int main(void)
{
	ecc_list list;
	uint32_t category = 99;
	char out[ECC_NUMBER_MAX + 1];
	ecc_list_init(&list);

	CHECK(ecc_normalize("9-1-1", out) == 0 && !strcmp(out, "911"));
	CHECK(ecc_normalize("(911) ;", out) == 0 && !strcmp(out, "911"));
	CHECK(ecc_normalize("+112", out) == 0 && !strcmp(out, "+112"));
	CHECK(ecc_normalize("", out) == -1 && ecc_normalize(NULL, out) == -1 && ecc_normalize("91a", out) == -1 &&
	      ecc_normalize("9+11", out) == -1 && ecc_normalize("12345678901234567", out) == -1 &&
	      ecc_normalize("911;1", out) == -1);

	/* before any list: defaults */
	CHECK(ecc_match(&list, "911", 1, &category) == 1 && category == 0);
	CHECK(ecc_match(&list, "112", 1, NULL) == 1 && ecc_match(NULL, "911", 1, NULL) == 1);
	CHECK(ecc_match(&list, "999", 1, NULL) == 0 && ecc_match(&list, "999", 0, NULL) == 1);
	CHECK(ecc_match(&list, "08", 0, NULL) == 1 && ecc_match(&list, "9110", 0, NULL) == 0 &&
	      ecc_match(&list, "5551234", 0, NULL) == 0 && ecc_match(&list, "", 0, NULL) == 0);

	struct ecc_ril_entry urc[] = {
		{"911", "311", "480", 0, 0, 8}, {"112", "", "", 0, 0, 8}, {"*911", "311", "480", 0, 0, 4},
		{"110", "", "", 1, 0, 1}, {"110", "", "", 2, 0, 2},           /* merged: police|ambulance */
		{NULL, "", "", 0, 0, 0}, {"", "", "", 0, 0, 0}, {"91x", "", "", 0, 0, 0},
		{"12345678901234567", "", "", 0, 0, 0},
	};
	CHECK(ecc_list_update(&list, urc, sizeof urc) == 0 && list.count == 4);
	CHECK(ecc_match(&list, "911", 1, &category) == 1 && category == 0);
	CHECK(ecc_match(&list, "*911", 1, NULL) == 1);
	CHECK(ecc_match(&list, "110", 1, &category) == 1 && category == 3 && list.entry[3].sources == 3);
	CHECK(ecc_match(&list, "999", 0, NULL) == 1);                    /* additions retain no-SIM defaults */
	struct ecc_ril_entry additions[]={{"*911","","",0,0,4},{"#911","","",0,0,4}};
	ecc_list defaults;ecc_list_init(&defaults);
	CHECK(ecc_list_update(&defaults,additions,sizeof additions)==0 &&
	      ecc_match(&defaults,"911",1,NULL)==1 && ecc_match(&defaults,"112",1,NULL)==1);
	struct ecc_ril_entry category_default[]={{"911","","",7,0,1}};
	CHECK(ecc_list_update(&defaults,category_default,sizeof category_default)==0 &&
	      ecc_match(&defaults,"911",1,&category)==1 && category==7);
	CHECK(ecc_match(&list, "9111", 1, NULL) == 0 && ecc_match(&list, "91", 1, NULL) == 0);
	CHECK(ecc_match(&list, "1 (10)", 1, NULL) == 1);

	/* malformed: previous list kept */
	CHECK(ecc_list_update(&list, urc, sizeof urc - 1) == -1 && list.count == 4);
	CHECK(ecc_list_update(&list, NULL, sizeof urc) == -1 && list.count == 4);
	static struct ecc_ril_entry many[ECC_MAX + 1];
	CHECK(ecc_list_update(&list, many, sizeof many) == -1 && list.count == 4);
	/* empty list: defaults again (SIM removed) */
	CHECK(ecc_list_update(&list, NULL, 0) == 0 && list.count == 0 && ecc_match(&list, "112", 1, NULL) == 1);
	/* full-size list of distinct numbers */
	static char names[ECC_MAX][8];
	for (int i = 0; i < ECC_MAX; i++) { snprintf(names[i], sizeof names[i], "9%03d", i); many[i].number = names[i]; many[i].categories = 0xFFFFFFFF; }
	CHECK(ecc_list_update(&list, many, sizeof many - sizeof many[0]) == 0 && list.count == ECC_MAX);
	CHECK(ecc_match(&list, "9127", 1, &category) == 1 && category == 0x7F);

	/* property extras: used only while no URC list exists */
	ecc_list_init(&list);
	ecc_extra_update(&list, "*911,#911,922,*272911");
	CHECK(list.extra_count == 4 && ecc_match(&list, "*911", 1, &category) == 1 && category == 0);
	CHECK(ecc_match(&list, "*272911", 1, NULL) == 1 && ecc_match(&list, "911", 1, NULL) == 1 && ecc_match(&list, "92", 1, NULL) == 0);
	ecc_extra_update(&list, ",,bad!,12345678901234567,933;,+1 12,");
	CHECK(list.extra_count == 2 && ecc_match(&list, "933", 1, NULL) == 1 && ecc_match(&list, "+112", 1, NULL) == 1 &&
	      ecc_match(&list, "*911", 1, NULL) == 0);
	ecc_extra_update(&list, NULL);
	CHECK(list.extra_count == 0);
	ecc_extra_update(&list, "*911");
	CHECK(ecc_list_update(&list, urc, sizeof urc) == 0 && ecc_match(&list, "*911", 1, NULL) == 1);
	struct ecc_ril_entry only[] = {{"911", "", "", 0, 0, 8}};
	CHECK(ecc_list_update(&list, only, sizeof only) == 0 && ecc_match(&list, "*911", 1, NULL) == 0); /* URC list wins */

	struct ecc_request_data request;
	struct ecc_dial dial;
	ecc_request(&request, &dial, "911", 0xFFFFFF83);
	CHECK(request.dial == &dial && !strcmp(dial.address, "911") && dial.clir == 0 && dial.uus == NULL &&
	      request.category == 3 && request.routing == 0 && request.testing == 0);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
