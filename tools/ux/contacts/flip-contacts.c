/* flip-contacts: import/export the contacts store from a shell (microSD, USB, ssh).
 *   flip-contacts import FILE.vcf [...]   add contacts from Android/Google/iPhone .vcf exports
 *   flip-contacts export [FILE.vcf]       vCard 3.0 (stdout without FILE), 0600, atomic, never overwrites
 *   flip-contacts preview FILE.vcf          what import would do (book unchanged)
 *   flip-contacts list | count
 *   flip-contacts speed                  the speed-dial keys in use: "KEY<TAB>ID<TAB>INDEX" (the contact and which of its
 *                                        numbers), one a line; no name or number (journeys keep the person's keys)
 *   flip-contacts ringtone NUMBER        the caller's ringtone: 0 the phone's (or no contact), 1..32 a tone, 255 none
 *   flip-contacts screen NUMBER          a call from NUMBER ("" withheld): 0 rings, 1 goes to voicemail (stock "Route to
 *                                        voicemail"), 2 is blocked (fc_screen)
 * FLIP_CONTACTS=<path> overrides /var/lib/flip/contacts. */
#define _POSIX_C_SOURCE 200809L
#include "contacts.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
	const char *path = getenv("FLIP_CONTACTS");
	if (argc < 2) {
		fprintf(stderr, "usage: flip-contacts import FILE.vcf... | export [FILE.vcf] | list | count\n");
		return 2;
	}
	fc_book *b = fc_open(path ? path : "/var/lib/flip/contacts");
	if (!b) { perror("contacts"); return 1; }
	int rc = 0;
	if (!strcmp(argv[1], "import") && argc >= 3) {
		int total = 0, read = 0;
		for (int i = 2; i < argc; i++) {
			int n = fc_import_vcard_file(b, argv[i]);
			if (n < 0) { fprintf(stderr, "%s: %s\n", argv[i], strerror(errno)); rc = 1; continue; }
			total += n;
			read++;
		}
		if (read && fc_save(b)) /* merges add numbers to existing contacts too */ { fprintf(stderr, "save: %s\n", strerror(errno)); rc = 1; }
		else printf("%d imported, %d contacts\n", total, fc_count(b)); /* duplicates merge, not counted */
	} else if (!strcmp(argv[1], "export")) {
		if (argc >= 3) { /* private 0600, atomic, never overwrites (EEXIST) */
			if (fc_export_vcard_file(b, argv[2], 0) < 0) { perror(argv[2]); rc = 1; }
		} else if (fc_export_vcard(b, stdout) < 0) { perror("export"); rc = 1; }
	} else if (!strcmp(argv[1], "list")) {
		for (int i = 0; i < fc_count(b); i++) {
			const fc_contact *c = fc_at(b, i);
			printf("%u\t%s%s", c->id, c->favorite ? "*" : "", c->name);
			for (int k = 0; k < c->n_numbers; k++) printf("\t%c:%s", c->numbers[k].type, c->numbers[k].number);
			putchar('\n');
		}
	} else if (!strcmp(argv[1], "preview") && argc == 3) {
		int nw = 0, al = 0, cards = fc_vcard_preview(b, argv[2], &nw, &al);
		if (cards < 0) { fprintf(stderr, "%s: %s\n", argv[2], strerror(errno)); rc = 1; }
		else printf("%d cards: %d new, %d already saved\n", cards, nw, al);
	} else if (!strcmp(argv[1], "count")) {
		printf("%d\n", fc_count(b));
	} else if (!strcmp(argv[1], "speed") && argc == 2) {
		for (int slot = FC_SPEED_FIRST; slot <= FC_SPEED_LAST; slot++) {
			int idx = 0;
			uint32_t id = fc_speed_get(b, slot, &idx);
			if (id) printf("%d\t%u\t%d\n", slot, id, idx);
		}
	} else if (!strcmp(argv[1], "ringtone") && argc == 3) {  /* the ring hook (flip-call-event) asks per call */
		const fc_contact *c = fc_lookup_number(b, argv[2], NULL);
		printf("%d\n", c ? c->ringtone : 0);
	} else if (!strcmp(argv[1], "screen") && argc == 3) {  /* the ring hook */
		const char *folder = getenv("FLIP_SETTINGS_DIR"), *emergency = getenv("FLIP_EMERGENCY_CALL");
		printf("%d\n", fc_screen(b, folder ? folder : FC_CALL_FILTER_FOLDER, emergency ? emergency : FC_EMERGENCY_CALL, argv[2]));
	} else {
		fprintf(stderr, "unknown command\n");
		rc = 2;
	}
	fc_close(b);
	return rc;
}
