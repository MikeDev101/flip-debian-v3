/* Addresses in a text, and its words: what a message's links are, what a file sent for one link holds, and what the
 * keypad selects by. No toolkit here: tested on the host (test_links.c). */
#ifndef LINKS_H
#define LINKS_H
#include <stdbool.h>
#include <stddef.h>

struct span { size_t start, end; };            /* bytes; end: the one after the last */

/* The next word at or after FROM: what stands between spaces, with the signs before it ("(") and after it (").") as
 * words of their own, so that a word is copied without them. An address is one word. false: none is left. */
bool text_word(const char *text, size_t from, struct span *word);
/* The next web address at or after FROM: with http:// or https://, beginning with www., or a name that ends as an
 * internet name does ("example.com", "bit.ly/3x"). Not a mail address. */
bool text_link(const char *text, size_t from, struct span *link);
/* LINK as an address to open: "https://" goes before one without a scheme. false: it does not fit. */
bool link_address(char *out, size_t size, const char *text, struct span link);
/* A file that is only the way one address was sent: Android's page for a link shared over Bluetooth, a .url or .webloc
 * file. HEAD: the whole of it, zero-terminated. false: it holds none, more than one, or more than that. */
bool link_file(char *out, size_t size, const char *name, const char *head);
#endif
