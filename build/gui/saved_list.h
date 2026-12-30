/* A list of addresses with names that its owner keeps in one file: Radio's stations, the browser's bookmarks. */
#ifndef SAVED_LIST_H
#define SAVED_LIST_H
#include "stations.h"
struct saved_list {
    struct stations list; enum { SAVED_UNREAD, SAVED_READ, SAVED_UNREADABLE } state;
    const char *first, *full;             /* what it holds until its first change; said when it is full */
};
void saved_list_read(struct saved_list *s, const char *path);        /* once, and again while it cannot be read */
/* The list with one put (or renamed), or taken away (name NULL): written first, changed here only when it was.
 * Says so itself when it fails. */
bool saved_list_change(struct saved_list *s, const char *path, const char *url, const char *name, const char *info);
/* The page that renames one: renamed(url, name) stores it and closes the page. */
void saved_list_rename(const char *url, const char *name, void (*renamed)(void *url, const char *name));
#endif
