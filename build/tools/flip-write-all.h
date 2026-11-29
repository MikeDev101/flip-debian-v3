/* Write all of BUFFER to FD: retried on EINTR and short writes. 0, or -1 with errno set (EIO when write makes no
 * progress). Shared by the radio adapter, the modem daemon and the event journal (was copied in each). */
#ifndef FLIP_WRITE_ALL_H
#define FLIP_WRITE_ALL_H
#include <errno.h>
#include <stddef.h>
#include <unistd.h>

static inline int flip_write_all(int fd, const void *buffer, size_t size)
{
    const char *p = buffer;
    while (size) {
        ssize_t n = write(fd, p, size);
        if (n > 0) { p += n; size -= (size_t)n; }
        else if (n == 0) { errno = EIO; return -1; }
        else if (errno != EINTR) return -1;
    }
    return 0;
}
#endif
