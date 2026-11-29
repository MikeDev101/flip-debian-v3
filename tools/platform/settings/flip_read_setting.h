#ifndef FLIP_READ_SETTING_H
#define FLIP_READ_SETTING_H

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdbool.h>
#include <string.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

/* Read a small regular preference file (under 64 bytes) into OUT without its trailing whitespace. Returns false
 * when it is missing, not a regular file, empty or too long; OUT is then "". */
static inline bool flip_read_setting_text(const char *path, char *out, size_t size)
{
    if (size) out[0] = '\0';
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return false;
    struct stat info;
    char text[64];
    size_t used = 0;
    if (fstat(fd, &info) == 0 && S_ISREG(info.st_mode)) {
        while (used < sizeof text) {
            ssize_t count = read(fd, text + used, sizeof text - used);
            if (count == 0) break;
            if (count < 0) {
                if (errno == EINTR) continue;
                used = 0;
                break;
            }
            used += (size_t)count;
        }
    }
    close(fd);
    if (!used || used == sizeof text || memchr(text, '\0', used)) return false;    /* a NUL inside: corrupt */
    while (used && isspace((unsigned char)text[used - 1])) used--;
    if (!used || used >= size) return false;
    memcpy(out, text, used); out[used] = '\0';
    return true;
}

/* Read a small regular preference file containing one decimal integer. */
static inline int flip_read_setting_int(const char *path, int fallback)
{
    char text[64];
    if (!flip_read_setting_text(path, text, sizeof text)) return fallback;
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno || end == text || *end || value < INT_MIN || value > INT_MAX) return fallback;
    return (int)value;
}

#endif
