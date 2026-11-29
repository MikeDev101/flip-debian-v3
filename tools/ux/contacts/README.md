# contacts: contacts + speed dial library (C, no dependencies)

For the static LVGL GUI: `contacts.h` / `contacts.c` (~10 KB ARM code). `make test` (host, ASan + UBSan, 116
checks incl. real-export shapes, review hardening, safe export and 3000 fuzz rounds), `make arm` (cross object).

| Need | Call |
|---|---|
| Contacts list (sorted) | `fc_open(path)`, `fc_count`, `fc_at(i)` |
| Add / edit / delete | `fc_add` (returns stable id, never reused), `fc_update`, `fc_delete`, then `fc_save` (atomic, 0600) |
| Caller ID, names in call log / messages | `fc_lookup_number(book, number, &which)`: AOSP loose compare (+1/national/00/011/trunk 0) |
| Smart dial on the dialer | `fc_search_digits(book, digits, out, max)`: T9 name at word starts, across words, initials-style jumps, number substring; `start/len` for the accent highlight; favourites first within a rank |
| Speed dial 2–9 (1 = voicemail from SIM/carrier) | `fc_speed_get/set/clear`; deleting a contact or its number clears the slot |
| Import / export | **.vcf from Android Contacts, Google Contacts, iPhone**: `fc_import_vcard_file(book, path)` (2.1/3.0/4.0, UTF-8 BOM, QP, charsets, folding, photos skipped, starred → favourite, duplicates merged), `fc_export_vcard` (3.0, re-imports into Android) |
| Export to a file | `fc_export_vcard_file(book, path, replace)`: 0600, mkstemp temp in the same dir, fsync, then `renameat2(RENAME_NOREPLACE)` (works on vfat microSD; `link()` fallback): EEXIST for an existing file/symlink/directory, a symlink target is never written; `replace=1` renames over the entry |
| Shell | `flip-contacts import FILE.vcf… / preview FILE / export [FILE] / list / count` (`make arm` builds it static) |

Store: `/var/lib/flip/contacts`, text, one line per contact; an unknown future format version opens read-only
and is never overwritten; an unreadable store makes `fc_open` fail (errno) instead of returning an empty book.
Saves use `mkstemp` (0600, exclusive, unpredictable) + fsync + rename + dir fsync. vCard import streams
(one 1 KB line in RAM; a 16 MB photo export adds < 4 MB RSS under ASan) and is all-or-nothing per file;
preview/import hold one temporary copy of the contacts array (~0.5 KB per contact). Budget (host, 5000 contacts): search 0.5 ms per keypress, caller ID 0.07 ms;
memory ~0.5 KB per contact.

Ringtone per contact (stock "Set ringtone"): `fc_ringtone_set(book, id, tone)` (0 the phone's, 1..32 a tone,
255 none); stored as `R ID<TAB>TONE` lines, which an older reader skips (it loses only the tones); add/update/edit
keep the stored tone whatever the struct passed holds. `flip-contacts ringtone NUMBER` prints the caller's tone for
the ring hook (flip-call-event).

Not yet: SIM phonebook import (`AT+CPBR`, modem side), contact photos (no), groups (later if wanted),
Hebrew/Cyrillic T9 (the 4058G keypad is Latin-only; number search still works for every script).
