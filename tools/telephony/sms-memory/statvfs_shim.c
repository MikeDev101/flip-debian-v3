/* HOST TEST ONLY (LD_PRELOAD): a statvfs whose usable space is set by a test.
 * For a path under FLIP_TEST_STATVFS_DIR, f_bavail becomes the bytes written in
 * FLIP_TEST_STATVFS_FILE ("<bytes>\n"), counted in 4 KiB fragments; any other
 * path, or a missing/unreadable file, gets the real answer. Never on the phone. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/statvfs.h>

static int faked(const char *path, struct statvfs *fs)
{
    const char *dir = getenv("FLIP_TEST_STATVFS_DIR"), *file = getenv("FLIP_TEST_STATVFS_FILE");
    if (!dir || !file || strncmp(path, dir, strlen(dir))) return 0;
    FILE *f = fopen(file, "re");
    unsigned long long bytes;
    int ok = f && fscanf(f, "%llu", &bytes) == 1;
    if (f) fclose(f);
    if (!ok) return 0;
    fs->f_frsize = fs->f_bsize = 4096;
    fs->f_bavail = bytes / 4096;
    if (fs->f_bfree < fs->f_bavail) fs->f_bfree = fs->f_bavail;
    if (fs->f_blocks < fs->f_bfree) fs->f_blocks = fs->f_bfree;
    return 1;
}

int statvfs(const char *path, struct statvfs *fs)
{
    static int (*real)(const char *, struct statvfs *);
    if (!real) real = (int (*)(const char *, struct statvfs *))dlsym(RTLD_NEXT, "statvfs");
    int result = real(path, fs);
    if (!result) {
        faked(path, fs);
        FILE *log = getenv("FLIP_TEST_STATVFS_LOG") ? fopen(getenv("FLIP_TEST_STATVFS_LOG"), "ae") : NULL;
        if (log) { fputs("statvfs\n", log); fclose(log); }
    }
    return result;
}
