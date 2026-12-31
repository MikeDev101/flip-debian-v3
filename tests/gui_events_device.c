/* Real ARM platform loop: descriptor events and isolated child reaping. */
#define _GNU_SOURCE
#include "flipui.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
static unsigned descriptor_seen,child_seen;
static void readable(int fd,short events,void *user)
{
    assert(events);assert(user==&descriptor_seen);char byte;
    assert(read(fd,&byte,1)==1 && byte=='x');descriptor_seen++;
    plat_unwatch_fd(fd);
}
static void child_done(int status,void *user)
{
    assert(user==&child_seen);assert(WIFEXITED(status) && WEXITSTATUS(status)==9);child_seen++;
}
/* As many at once as a phone in use has, and as many again: each is accepted and each is heard. */
static unsigned heard;
static void one_heard(int fd,short events,void *user)
{
    (void)events;(void)user;char byte;assert(read(fd,&byte,1)==1);heard++;plat_unwatch_fd(fd);
}
static void many(void)
{
    enum {MANY=40};int pipes[MANY][2];
    for(unsigned i=0;i<MANY;i++) {
        assert(!pipe2(pipes[i],O_CLOEXEC|O_NONBLOCK));
        assert(plat_watch_fd(pipes[i][0],one_heard,NULL));
    }
    for(unsigned i=0;i<MANY;i++)assert(write(pipes[i][1],"x",1)==1);
    for(unsigned n=0;n<20 && heard<MANY;n++)plat_poll(100);
    assert(heard==MANY);
    for(unsigned i=0;i<MANY;i++){close(pipes[i][0]);close(pipes[i][1]);}
}
int main(void)
{
    plat_init();int descriptors[2];assert(!pipe2(descriptors,O_CLOEXEC|O_NONBLOCK));
    assert(plat_watch_fd(descriptors[0],readable,&descriptor_seen));
    assert(!plat_watch_fd(descriptors[0],readable,&descriptor_seen));
    assert(write(descriptors[1],"x",1)==1);
    pid_t watched=fork();assert(watched>=0);if(!watched)_exit(9);
    assert(plat_watch_child(watched,child_done,&child_seen));
    pid_t foreign=fork();assert(foreign>=0);if(!foreign)_exit(7);
    for(unsigned n=0;n<20 && (!descriptor_seen || !child_seen);n++)plat_poll(100);
    assert(descriptor_seen==1 && child_seen==1);
    int status;assert(waitpid(foreign,&status,0)==foreign);
    assert(WIFEXITED(status) && WEXITSTATUS(status)==7);
    for(unsigned n=0;n<2;n++)plat_poll(0);
    assert(descriptor_seen==1 && child_seen==1);
    many();
    close(descriptors[0]);close(descriptors[1]);plat_shutdown();
    puts("GUI descriptor callback, one-shot child callback, 40 descriptors at once and foreign child preservation: OK");return 0;
}
