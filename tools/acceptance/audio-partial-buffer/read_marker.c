/* Test-only synchronization: observe an actual PCM read without changing it. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

ssize_t __real_read(int fd, void *buffer, size_t count);
ssize_t __real___read_chk(int fd, void *buffer, size_t count, size_t size);

static ssize_t mark_read(int fd, size_t count, ssize_t result)
{
    int saved_errno = errno;
    struct stat info;
    const char *path = getenv("FLIP_AUDIO_PCM_READ_MARKER");
    if (result > 0 && count == 1920 && path &&
        !fstat(fd, &info) && S_ISSOCK(info.st_mode)) {
        int marker = open(path, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
        if (marker >= 0) close(marker);
    }
    errno = saved_errno;
    return result;
}

ssize_t __wrap_read(int fd, void *buffer, size_t count)
{
    return mark_read(fd, count, __real_read(fd, buffer, count));
}

ssize_t __wrap___read_chk(int fd, void *buffer, size_t count, size_t size)
{
    return mark_read(fd, count, __real___read_chk(fd, buffer, count, size));
}
