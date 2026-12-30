/* flip contacts + speed dial: dependency-free C (links into the static LVGL GUI).
 *
 * Store: one UTF-8 text file (default /var/lib/flip/contacts), replaced atomically (tmp + fsync + rename +
 * dir fsync, mode 0600). Loaded whole into memory (~0.5 KB per contact); typical books are a few hundred.
 * IDs are stable: a persisted counter, never reused. Contacts are kept sorted by name (case-insensitive).
 * Number matching follows AOSP PhoneNumberUtils.compare (loose): same digits, or >= 7 trailing digits equal
 * with only a country/trunk prefix left over, so +1 / national / international forms of any country match.
 * Smart dial follows AOSP SmartDialNameMatcher: T9 at word starts, across consecutive words, and initials;
 * plus number substring.
 */
#ifndef FLIP_CONTACTS_H
#define FLIP_CONTACTS_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define FC_NAME_MAX 64     /* bytes incl. NUL, UTF-8 */
#define FC_NUMBER_MAX 33   /* digits, '+', '*', '#', ',' ';' (pause/wait) */
#define FC_EMAIL_MAX 64
#define FC_NOTE_MAX 96
#define FC_NUMBERS 6
#define FC_MAX_CONTACTS 5000
#define FC_SPEED_FIRST 2   /* slot 1 is voicemail (from the SIM / carrier), not stored here */
#define FC_SPEED_LAST 9

enum fc_type { FC_MOBILE = 'm', FC_HOME = 'h', FC_WORK = 'w', FC_OTHER = 'o' };

typedef struct {
	char type; /* enum fc_type */
	char number[FC_NUMBER_MAX];
} fc_number;

typedef struct {
	uint32_t id; /* 0 = not yet stored */
	uint8_t favorite;
	uint8_t n_numbers;
	char name[FC_NAME_MAX];
	fc_number numbers[FC_NUMBERS];
	char email[FC_EMAIL_MAX];
	char note[FC_NOTE_MAX];
	uint8_t ringtone; /* 0: the phone's ringtone; 1..FC_TONE_MAX: that tone; FC_TONE_SILENT: none. Set only with
	                   * fc_ringtone_set: add/update/edit keep the stored value whatever the struct passed holds */
	uint8_t voicemail; /* 1: its calls go to voicemail unanswered (stock "Route to voicemail"); set only with
	                    * fc_voicemail_set, kept by add/update/edit as the ringtone is */
} fc_contact;

#define FC_TONE_MAX 32
#define FC_TONE_SILENT 255

typedef struct {
	uint32_t id;
	uint8_t number_index; /* which number matched (or the speed-dial number) */
	uint8_t kind;         /* 0 name (contiguous), 1 name (jumps between words, e.g. initials), 2 number */
	uint16_t start, len;  /* matched byte range: in name (first contiguous run) or in numbers[number_index] */
} fc_match;

typedef struct fc_book fc_book;

/* open: missing file = empty book; corrupt lines are skipped (counted in fc_skipped). NULL with errno set on
 * OOM or when the store exists but cannot be read (so an unreadable book is never overwritten). */
fc_book *fc_open(const char *path);
void fc_close(fc_book *b);
int fc_save(fc_book *b); /* 0 ok, -1 errno set; atomic: mkstemp(0600) + fsync + rename + dir fsync.
                          * ESTALE: the store changed on disk since this book read/wrote it (CLI import, sync):
                          * reopen and redo the edit, never overwrite the other writer's changes. */
int fc_skipped(const fc_book *b);

int fc_count(const fc_book *b);
const fc_contact *fc_at(const fc_book *b, int index); /* sorted by name */
const fc_contact *fc_get(const fc_book *b, uint32_t id);

/* add/update copy the struct; strings are truncated at a UTF-8 boundary and numbers normalised
 * (spaces, dashes, dots, parentheses removed). add returns the new id, 0 on error (full/invalid). */
int fc_normalize_number(char *dst, size_t cap, const char *src);
uint32_t fc_add(fc_book *b, const fc_contact *c);
int fc_update(fc_book *b, const fc_contact *c); /* by c->id; 0 ok, -1 not found/invalid */
/* strict validated edit for interactive editors: requires a non-empty name and accepts up to FC_NUMBERS valid numbers
 * (invalid numbers fail with EINVAL instead of being dropped), checks *before matches the live record when
 * updating (else ESTALE), and remaps speed-dial slots from origin[0..after->n_numbers-1] (-1 for added fields)
 * to their exact post-sanitize positions. fc_save_edit stages on a clone and commits only if fc_save succeeds. */
uint32_t fc_edit(fc_book *b, const fc_contact *before, const fc_contact *after, const int *origin);
uint32_t fc_save_edit(fc_book *b, const fc_contact *before, const fc_contact *after, const int *origin);
int fc_delete(fc_book *b, uint32_t id);         /* also clears speed-dial slots that pointed to it */
/* stock Contacts "Set ringtone": 0 ok; -1 EINVAL (no such contact, or a tone outside 0, 1..FC_TONE_MAX, FC_TONE_SILENT).
 * Stored as an "R ID<TAB>TONE" line, which an older reader skips (it loses only the tones, never a contact). */
int fc_ringtone_set(fc_book *b, uint32_t id, int tone);
/* stock Contacts "Route to voicemail" (CallerInfo shouldSendToVoicemail): 0 ok; -1 EINVAL (no such contact, or not 0/1).
 * Stored as a third field of the R line ("R ID<TAB>TONE<TAB>1"): an older reader keeps the tone and loses the flag. */
int fc_voicemail_set(fc_book *b, uint32_t id, int on);

/* caller id: contact owning a number (loose compare); *which = number index. NULL if none. */
const fc_contact *fc_lookup_number(const fc_book *b, const char *number, int *which);
int fc_number_equal(const char *a, const char *b);

/* What happens to an incoming call from NUMBER ("" when it is withheld), decided here for the ring hook and the interface
 * alike. FOLDER holds the person's settings: "call_filter" (0 anyone, 1 anyone except the kinds switched on in
 * "call_filter_unknown" (in no contact) and "call_filter_restricted" (withheld), 2 contacts only) and "blocked_numbers"
 * (one a line). A blocked number is blocked whatever else holds. For 48 hours after an emergency call (EMERGENCY, a file
 * touched when one is dialled) nobody is, as in stock: its operator may call back. What cannot be read blocks nobody. */
enum fc_screened { FC_RINGS, FC_TO_VOICEMAIL, FC_BLOCKED };
#define FC_CALL_FILTER_FOLDER "/etc/flip"
#define FC_EMERGENCY_CALL "/var/lib/flip/emergency-call"
enum fc_screened fc_screen(const fc_book *b, const char *folder, const char *emergency, const char *number);

/* smart dial: digits typed on the keypad -> up to max matches, best first. Returns count. */
int fc_search_digits(const fc_book *b, const char *digits, fc_match *out, int max);
char fc_t9(uint32_t codepoint); /* '2'..'9', or 0 if the character has no key */

/* speed dial 2..9: -1 bad slot; get returns 0 if empty */
int fc_speed_set(fc_book *b, int slot, uint32_t id, int number_index);
int fc_speed_clear(fc_book *b, int slot);
uint32_t fc_speed_get(const fc_book *b, int slot, int *number_index);

/* vCard 2.1/3.0/4.0 import (.vcf exported by Android Contacts, Google Contacts, iPhone): FN/N, TEL with TYPE,
 * EMAIL, NOTE, CATEGORIES:starred -> favourite; folding, QUOTED-PRINTABLE, charsets, UTF-8 BOM; PHOTO and
 * unknown properties skipped. Returns contacts added; duplicates (same name + a shared number) are merged,
 * and a number repeated in one card is kept once. */
int fc_import_vcard(fc_book *b, const char *buf, size_t len);
int fc_export_vcard(const fc_book *b, FILE *out); /* vCard 3.0, favourites as CATEGORIES:starred; flushes; -1 on write error */
/* export to a file: private 0600, written to an mkstemp temp in the same directory, fsync'd, then published.
 * replace=0: never overwrites (EEXIST if anything exists at path: file, symlink, directory); replace=1:
 * atomic rename over the entry (a symlink is replaced, its target never written). Returns contacts
 * written, or -1 with errno and nothing left behind. STABLE API. */
int fc_export_vcard_file(const fc_book *b, const char *path, int replace);
/* one contact as a .vcf for Share (same guarantees as above, replace=1). -1/ENOENT if the id is unknown. */
int fc_export_contact_file(const fc_book *b, uint32_t id, const char *path);
/* .vcf from Android/Google/iPhone, streamed (RAM: one 1 KB line, any file size); all or nothing: on a read
 * error returns -1 and the book is unchanged. Call fc_save afterwards. */
int fc_import_vcard_file(fc_book *b, const char *path);
/* for the "Import?" prompt: dry run, book unchanged. Returns cards in the file (-1 I/O error); *new_contacts
 * would be added, *already match saved contacts (merged: missing numbers/favourite added). STABLE API. */
int fc_vcard_preview(const fc_book *b, const char *path, int *new_contacts, int *already);

#endif
