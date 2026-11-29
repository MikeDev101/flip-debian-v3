/* Volume identity, the same rule as flip-music-index's volume_id(): "phone" under phone storage; on a microSD
 * mount the file system's own serial (FAT12/16/32 and exFAT volume ID, ext2/3/4 UUID) read from the start of the
 * mount's source device, so that two cards mounted at one place are told apart; "unknown:<mount>" when it cannot
 * be read. No toolkit; host-tested (test_volume.py compares it with the indexer on real mkfs images). */
#define _GNU_SOURCE
#include "music_volume.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void unoctal(char *text)                        /* mountinfo writes space, tab, newline, \ as \ooo */
{
    char *out = text;
    for (char *in = text; *in; in++) {
        if (in[0] == '\\' && in[1] >= '0' && in[1] <= '7' && in[2] >= '0' && in[2] <= '7' && in[3] >= '0' && in[3] <= '7') {
            *out++ = (char)((in[1] - '0') * 64 + (in[2] - '0') * 8 + (in[3] - '0')); in += 3;
        } else *out++ = *in;
    }
    *out = 0;
}
static bool under(const char *path, const char *root)
{
    size_t n = strlen(root);
    while (n > 1 && root[n - 1] == '/') n--;
    return !strncmp(path, root, n) && (path[n] == '/' || !path[n]);
}
static void serial_of(const char *type, const char *source, const char *mount, char *id, size_t size)
{
    unsigned char head[2048] = {0};
    char device[4096]; const char *devices = getenv("FLIP_MUSIC_TEST_DEVICES");   /* host tests: images for /dev */
    const char *base = strrchr(source, '/');
    int written = devices ? snprintf(device, sizeof device, "%.2047s/%.2047s", devices, base ? base + 1 : source)
                          : snprintf(device, sizeof device, "%.4095s", source);
    int fd = written > 0 && (size_t)written < sizeof device ? open(device, O_RDONLY | O_CLOEXEC | O_NONBLOCK) : -1;
    ssize_t got = fd >= 0 ? pread(fd, head, sizeof head, 0) : -1;
    if (fd >= 0) close(fd);
    unsigned long serial;
    if (!strncmp(type, "ext", 3) && type[3] >= '2' && type[3] <= '4' && !type[4] && got >= 1024 + 0x78 &&
        head[1024 + 0x38] == 0x53 && head[1024 + 0x39] == 0xef) {
        int n = snprintf(id, size, "ext:");
        for (unsigned i = 0; i < 16 && n > 0 && (size_t)n < size; i++) n += snprintf(id + n, size - (size_t)n, "%02x", head[1024 + 0x68 + i]);
        return;
    }
    if (!strcmp(type, "exfat") && got >= 0x68 && !memcmp(head + 3, "EXFAT   ", 8)) {
        serial = head[0x64] | head[0x65] << 8 | head[0x66] << 16 | (unsigned long)head[0x67] << 24;
        snprintf(id, size, "exfat:%08lx", serial); return;
    }
    if ((!strcmp(type, "vfat") || !strcmp(type, "msdos")) && got >= 512 && head[510] == 0x55 && head[511] == 0xaa) {
        unsigned at = !memcmp(head + 0x52, "FAT32   ", 8) && head[0x42] == 0x29 ? 0x43 : head[0x26] == 0x29 ? 0x27 : 0;
        if (at) {
            serial = head[at] | head[at + 1] << 8 | head[at + 2] << 16 | (unsigned long)head[at + 3] << 24;
            snprintf(id, size, "vfat:%08lx", serial); return;
        }
    }
    snprintf(id, size, "unknown:%s", mount);
}
bool music_volume_of(const char *path, const char *phone_root, const char *mounts, char *id, size_t size)
{
    if (!path || path[0] != '/') return false;
    FILE *file = fopen(mounts ? mounts : "/proc/self/mountinfo", "re");
    char *line = NULL; size_t capacity = 0; bool found = false; size_t best = 0;
    while (file && getline(&line, &capacity, file) >= 0) {
        char *separator = strstr(line, " - "), mount[4096], type[64], source[4096];
        if (!separator || sscanf(separator + 3, "%63s %4095s", type, source) != 2 || strncmp(source, "/dev/mmcblk1", 12) ||
            sscanf(line, "%*s %*s %*s %*s %4095s", mount) != 1) continue;
        unoctal(mount); unoctal(source);
        if (under(path, mount) && strlen(mount) >= best) { best = strlen(mount); serial_of(type, source, mount, id, size); found = true; }
    }
    free(line);
    if (file) fclose(file);
    if (found) return true;
    if (phone_root && under(path, phone_root)) { snprintf(id, size, "phone"); return true; }
    return false;
}
