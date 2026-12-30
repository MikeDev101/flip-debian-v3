/* A request to flip-hookd (build/tools/flip-hookd.c): the program and its arguments, NUL-separated. The reply on the
 * connection is its wait status; closing the connection before that ends the program. */
#ifndef FLIP_HOOK_H
#define FLIP_HOOK_H
#include <errno.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#ifndef FLIP_HOOK_SOCKET
#define FLIP_HOOK_SOCKET "/run/flip-hookd.sock"
#endif

/* The request sent: the connection its reply comes on, or -1 (errno; E2BIG: too long). */
static int flip_hook_send(char *const arguments[])
{
    char message[1024];size_t length=0;
    for (size_t i=0;arguments[i];i++) {
        size_t n=strlen(arguments[i])+1;
        if (length+n>sizeof message) {errno=E2BIG;return -1;}
        memcpy(message+length,arguments[i],n);length+=n;
    }
    struct sockaddr_un address={.sun_family=AF_UNIX,.sun_path=FLIP_HOOK_SOCKET};
    int fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
    if (fd<0||connect(fd,(struct sockaddr *)&address,sizeof address)||send(fd,message,length,MSG_NOSIGNAL)!=(ssize_t)length) {
        int error=errno;
        if (fd>=0) close(fd);
        errno=error;
        return -1;
    }
    return fd;
}
#endif
