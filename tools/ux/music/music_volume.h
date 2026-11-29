#ifndef MUSIC_VOLUME_H
#define MUSIC_VOLUME_H
#include <stdbool.h>
#include <stddef.h>
/* The identity of the volume holding PATH, as the index writes it ("phone", "vfat:1a2b3c4d", "exfat:…", "ext:<uuid>",
 * "unknown:<mount>"). mounts: a mountinfo file (NULL: /proc/self/mountinfo). false: PATH is on no storage root. */
bool music_volume_of(const char *path, const char *phone_root, const char *mounts, char *id, size_t size);
#endif
