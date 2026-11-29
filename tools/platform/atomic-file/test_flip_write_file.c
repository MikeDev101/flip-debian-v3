/* flip_write_file(): every system call it makes is replaced here and failed in turn, so each boundary of the
 * publication is told apart: before the rename the target must be untouched and nothing left behind; after it
 * the new content must be in place and the result must say "unconfirmed", never "failed".
 *   cc -std=c11 -D_GNU_SOURCE -Wall -Wextra -Werror -fsanitize=address,undefined test_flip_write_file.c && ./a.out
 * (also built for ARM and run under qemu-arm by tools/test-all.sh) */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* ---- fault injection: fail the Nth call of one kind with a chosen errno ---- */
enum { T_OPEN, T_FLOCK, T_FSTATAT, T_UNLINKAT, T_OPENAT, T_FCHOWN, T_FCHMOD, T_WRITE, T_FSYNC, T_CLOSE, T_RENAMEAT, T_KINDS };
static const char *const kind_name[T_KINDS] = {"open", "flock", "fstatat", "unlinkat", "openat", "fchown", "fchmod", "write", "fsync", "close", "renameat"};
static int calls[T_KINDS], fail_call[T_KINDS], fail_errno[T_KINDS], fail_repeat[T_KINDS];
static size_t write_chunk;                 /* 0 = as asked; else at most this many bytes per write() */
static int write_zero;                     /* write() returns 0 */
static int hit(int kind)
{
	int n = ++calls[kind];
	if (fail_call[kind] && n >= fail_call[kind] && n < fail_call[kind] + (fail_repeat[kind] ? fail_repeat[kind] : 1)) { errno = fail_errno[kind]; return 1; }
	return 0;
}
static void plan_clear(void) { memset(calls, 0, sizeof calls); memset(fail_call, 0, sizeof fail_call); memset(fail_repeat, 0, sizeof fail_repeat); write_chunk = 0; write_zero = 0; }
static void plan(int kind, int nth, int error) { plan_clear(); fail_call[kind] = nth; fail_errno[kind] = error; }

static int t_open(const char *p, int f) { return hit(T_OPEN) ? -1 : open(p, f); }
static int t_flock(int fd, int op) { return hit(T_FLOCK) ? -1 : flock(fd, op); }
static int t_fstatat(int d, const char *p, struct stat *s, int f) { return hit(T_FSTATAT) ? -1 : fstatat(d, p, s, f); }
static int t_unlinkat(int d, const char *p, int f) { return hit(T_UNLINKAT) ? -1 : unlinkat(d, p, f); }
static int t_openat(int d, const char *p, int f, mode_t m) { return hit(T_OPENAT) ? -1 : openat(d, p, f, m); }
static int t_fchown(int fd,uid_t uid,gid_t gid) {return hit(T_FCHOWN)?-1:fchown(fd,uid,gid);}
static int t_fchmod(int fd, mode_t m) { return hit(T_FCHMOD) ? -1 : fchmod(fd, m); }
static ssize_t t_write(int fd, const void *b, size_t n)
{
	if (hit(T_WRITE)) return -1;
	if (write_zero) return 0;
	return write(fd, b, write_chunk && n > write_chunk ? write_chunk : n);
}
static int t_fsync(int fd) { return hit(T_FSYNC) ? -1 : fsync(fd); }
static int t_close(int fd) { if (hit(T_CLOSE)) { int e = errno; close(fd); errno = e; return -1; } return close(fd); }
static int t_renameat(int a, const char *p, int b, const char *q) { return hit(T_RENAMEAT) ? -1 : renameat(a, p, b, q); }

#define FLIP_WRITE_LOCK_TRIES 3
#define open t_open
#define flock t_flock
#define fstatat t_fstatat
#define unlinkat t_unlinkat
#define openat t_openat
#define fchown t_fchown
#define fchmod t_fchmod
#define write t_write
#define fsync t_fsync
#define close t_close
#define renameat t_renameat
#include "flip_write_file.h"
#undef open
#undef flock
#undef fstatat
#undef unlinkat
#undef openat
#undef fchown
#undef fchmod
#undef write
#undef fsync
#undef close
#undef renameat

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s) errno=%d\n", __FILE__, __LINE__, #c, errno); } } while (0)

static char root[256], target[320];
static const char *at(const char *name) { static char p[4][400]; static unsigned i; char *o = p[i++ % 4]; snprintf(o, 400, "%s/%s", root, name); return o; }
static void put(const char *path, const char *text, mode_t mode) { int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600); (void)!write(fd, text, strlen(text)); fchmod(fd, mode); close(fd); }
static int is(const char *path, const char *text)
{
	char buffer[4096]; int fd = open(path, O_RDONLY); if (fd < 0) return 0;
	ssize_t n = read(fd, buffer, sizeof buffer - 1); close(fd);
	return n >= 0 && (size_t)n == strlen(text) && !memcmp(buffer, text, (size_t)n);
}
static int entries(void) { int n = 0; DIR *d = opendir(root); struct dirent *e; while ((e = readdir(d))) if (strcmp(e->d_name, ".") && strcmp(e->d_name, "..")) n++; closedir(d); return n; }
static int open_fds(void) { int n = 0; DIR *d = opendir("/proc/self/fd"); while (readdir(d)) n++; closedir(d); return n; }
static mode_t mode_of(const char *path) { struct stat st; return lstat(path, &st) ? 0 : st.st_mode & 07777; }
static enum flip_write_result put_new(const char *text) { return flip_write_file(target, text, strlen(text), 0600); }

static void basics(void)
{
	plan_clear();
	CHECK(put_new("first\n") == FLIP_WRITE_OK && is(target, "first\n") && mode_of(target) == 0600 && entries() == 1);
	CHECK(put_new("second, longer\n") == FLIP_WRITE_OK && is(target, "second, longer\n") && entries() == 1);
	CHECK(put_new("") == FLIP_WRITE_OK && is(target, "") && entries() == 1);                    /* empty is a value too */
	for (int i = 0; i < 200; i++) { char text[32]; snprintf(text, sizeof text, "value %d\n", i); if (put_new(text) != FLIP_WRITE_OK || !is(target, text)) { CHECK(!"repeated calls"); break; } }
	CHECK(entries() == 1);
	/* the mode asked for, exactly, whatever the umask and whatever the old file had */
	mode_t old = umask(0);
	CHECK(flip_write_file(target, "a", 1, 0600) == FLIP_WRITE_OK && mode_of(target) == 0600);
	umask(077);
	CHECK(flip_write_file(target, "b", 1, 0644) == FLIP_WRITE_OK && mode_of(target) == 0644);
	umask(old);
	put(target, "was world readable", 0666);
	CHECK(put_new("private now") == FLIP_WRITE_OK && mode_of(target) == 0600);
	put(target, "read-only file", 0400);                                 /* the directory decides, as for any rename */
	CHECK(put_new("replaced") == FLIP_WRITE_OK && is(target, "replaced"));
	/* largest size, and one byte more */
	char *big = malloc(FLIP_WRITE_MAX + 1); memset(big, 'x', FLIP_WRITE_MAX + 1);
	struct stat st;
	CHECK(flip_write_file(target, big, FLIP_WRITE_MAX, 0600) == FLIP_WRITE_OK && !stat(target, &st) && st.st_size == FLIP_WRITE_MAX);
	put(target, "kept", 0600); errno = 0;
	CHECK(flip_write_file(target, big, FLIP_WRITE_MAX + 1, 0600) == FLIP_WRITE_FAILED && errno == EFBIG && is(target, "kept"));
	free(big);
	/* arguments that cannot be a file */
	char longname[600]; size_t used = strlen(root); memcpy(longname, root, used); longname[used++] = '/';
	memset(longname + used, 'n', 241); longname[used + 241] = 0;
	errno = 0; CHECK(flip_write_file(longname, "x", 1, 0600) == FLIP_WRITE_FAILED && errno == ENAMETOOLONG);
	errno = 0; CHECK(flip_write_file(NULL, "x", 1, 0600) == FLIP_WRITE_FAILED && errno == EINVAL);
	errno = 0; CHECK(flip_write_file(target, NULL, 1, 0600) == FLIP_WRITE_FAILED && errno == EINVAL);
	errno = 0; CHECK(flip_write_file("", "x", 1, 0600) == FLIP_WRITE_FAILED && errno == ENAMETOOLONG);
	errno = 0; CHECK(flip_write_file(at(""), "x", 1, 0600) == FLIP_WRITE_FAILED && errno == EINVAL);          /* "dir/" */
	errno = 0; CHECK(flip_write_file(at(".."), "x", 1, 0600) == FLIP_WRITE_FAILED && errno == EINVAL);
	errno = 0; CHECK(flip_write_file(at("missing/file"), "x", 1, 0600) == FLIP_WRITE_FAILED && errno == ENOENT);
	CHECK(entries() == 1 && is(target, "kept"));
	/* a bare name is relative to the current directory */
	char here[256]; CHECK(getcwd(here, sizeof here) && !chdir(root));
	CHECK(flip_write_file("relative", "r", 1, 0600) == FLIP_WRITE_OK && is(at("relative"), "r"));
	CHECK(!chdir(here) && !unlink(at("relative")));
}

/* Every call that can fail before the rename: FAILED, errno kept, target and directory exactly as they were. */
static void failures_before_publication(void)
{
	static const struct { int kind, nth, error; } cases[] = {
		{T_OPEN, 1, EACCES}, {T_FLOCK, 1, EIO}, {T_FSTATAT, 1, EACCES}, {T_UNLINKAT, 1, EPERM}, {T_OPENAT, 1, EACCES},
		{T_OPENAT, 1, ENOSPC}, {T_FCHMOD, 1, EPERM}, {T_WRITE, 1, ENOSPC}, {T_WRITE, 3, EIO}, {T_WRITE, 1, EDQUOT},
		{T_FSYNC, 1, EIO}, {T_CLOSE, 1, EIO}, {T_RENAMEAT, 1, EACCES}, {T_RENAMEAT, 1, EXDEV},
	};
	for (int existing = 0; existing < 2; existing++) for (size_t i = 0; i < sizeof cases / sizeof *cases; i++) {
		unlink(target); if (existing) put(target, "the old value", 0640);
		int before = entries(), fds = open_fds();
		plan(cases[i].kind, cases[i].nth, cases[i].error); write_chunk = 4;        /* several writes, so "the 3rd" exists */
		errno = 0;
		enum flip_write_result r = put_new("the new value, long enough for several writes\n");
		int e = errno; plan_clear();
		if (r != FLIP_WRITE_FAILED || e != cases[i].error || entries() != before || open_fds() != fds ||
		    (existing ? !is(target, "the old value") || mode_of(target) != 0640 : !access(target, F_OK))) {
			fails++; fprintf(stderr, "before-publication case %s #%d errno %d (existing=%d): result %d errno %d entries %d->%d fds %d->%d\n",
					 kind_name[cases[i].kind], cases[i].nth, cases[i].error, existing, r, e, before, entries(), fds, open_fds());
		}
		checks++;
	}
}

/* The directory sync comes after the rename: the new content is there, and the result must say so. */
static void failure_after_publication(void)
{
	for (int existing = 0; existing < 2; existing++) {
		unlink(target); if (existing) put(target, "the old value", 0640);
		int fds = open_fds();
		plan(T_FSYNC, 2, EIO); errno = 0;                                            /* 1st = the file, 2nd = the directory */
		enum flip_write_result r = put_new("the new value");
		int e = errno; plan_clear();
		CHECK(r == FLIP_WRITE_UNCONFIRMED && e == EIO && is(target, "the new value") && mode_of(target) == 0600);
		CHECK(entries() == 1 && open_fds() == fds);
	}
	/* a failing close of the directory handle afterwards changes nothing: the work is done and synced */
	plan(T_CLOSE, 2, EIO); CHECK(put_new("closed badly") == FLIP_WRITE_OK && is(target, "closed badly")); plan_clear();
}

static void interrupted_and_short_calls(void)
{
	const char *text = "interrupted, one byte at a time, and still complete\n";
	plan_clear(); write_chunk = 1;
	CHECK(put_new(text) == FLIP_WRITE_OK && is(target, text) && calls[T_WRITE] == (int)strlen(text));
	plan(T_WRITE, 2, EINTR); fail_repeat[T_WRITE] = 3; write_chunk = 7;                    /* EINTR three times mid-way */
	CHECK(put_new(text) == FLIP_WRITE_OK && is(target, text));
	plan(T_FSYNC, 1, EINTR); fail_repeat[T_FSYNC] = 2;                                     /* file sync interrupted twice */
	CHECK(put_new("sync retried") == FLIP_WRITE_OK && is(target, "sync retried") && calls[T_FSYNC] == 4);
	plan(T_FSYNC, 2, EINTR);                                                               /* directory sync interrupted once */
	CHECK(put_new("directory sync retried") == FLIP_WRITE_OK && is(target, "directory sync retried") && calls[T_FSYNC] == 3);
	plan(T_FLOCK, 1, EINTR);                                                               /* lock attempt interrupted: tried again */
	CHECK(put_new("lock retried") == FLIP_WRITE_OK && is(target, "lock retried"));
	plan_clear(); write_zero = 1; errno = 0;                                               /* a device that accepts nothing */
	put(target, "kept", 0600);
	CHECK(put_new("never written") == FLIP_WRITE_FAILED && errno == EIO && is(target, "kept") && entries() == 1);
	plan_clear();
}

static void targets_that_are_not_ours_to_replace(void)
{
	plan_clear(); unlink(target);
	put(at("elsewhere"), "someone else's file", 0600);
	CHECK(!symlink(at("elsewhere"), target)); errno = 0;
	CHECK(put_new("through a link") == FLIP_WRITE_FAILED && errno == ELOOP && is(at("elsewhere"), "someone else's file"));
	struct stat st; CHECK(!lstat(target, &st) && S_ISLNK(st.st_mode) && entries() == 2);
	unlink(target); CHECK(!symlink(at("nowhere"), target)); errno = 0;                     /* dangling link */
	CHECK(put_new("x") == FLIP_WRITE_FAILED && errno == ELOOP && access(at("nowhere"), F_OK));
	unlink(target); CHECK(!mkdir(target, 0700)); errno = 0;
	CHECK(put_new("x") == FLIP_WRITE_FAILED && errno == EISDIR && !lstat(target, &st) && S_ISDIR(st.st_mode));
	rmdir(target); CHECK(!mkfifo(target, 0600)); errno = 0;
	CHECK(put_new("x") == FLIP_WRITE_FAILED && errno == EINVAL && !lstat(target, &st) && S_ISFIFO(st.st_mode));
	unlink(target); unlink(at("elsewhere")); CHECK(entries() == 0);
}

static void leftovers_and_locking(void)
{
	plan_clear(); put(target, "current", 0600);
	char staging[400]; snprintf(staging, sizeof staging, "%s", at(".setting.flipw"));   /* at() reuses its buffers */
	put(staging, "half of an interrupted wr", 0600);                                       /* power was cut mid-write earlier */
	CHECK(put_new("after the leftover") == FLIP_WRITE_OK && is(target, "after the leftover") && entries() == 1);
	put(at("victim"), "must survive", 0600); CHECK(!symlink(at("victim"), staging));       /* a link planted at the staging name */
	CHECK(put_new("not through the planted link") == FLIP_WRITE_OK && is(target, "not through the planted link"));
	CHECK(is(at("victim"), "must survive") && entries() == 2);
	unlink(at("victim"));
	CHECK(!mkdir(staging, 0700)); errno = 0;                                               /* something we cannot clear */
	CHECK(put_new("blocked") == FLIP_WRITE_FAILED && errno == EISDIR && is(target, "not through the planted link"));
	rmdir(staging);
	/* another writer holds the directory: bounded wait, then EBUSY, nothing touched; free again afterwards */
	int other = open(root, O_RDONLY | O_DIRECTORY); CHECK(other >= 0 && !flock(other, LOCK_EX));
	struct timespec a, b; clock_gettime(CLOCK_MONOTONIC, &a); errno = 0;
	CHECK(put_new("while locked") == FLIP_WRITE_FAILED && errno == EBUSY && is(target, "not through the planted link") && entries() == 1);
	clock_gettime(CLOCK_MONOTONIC, &b);
	CHECK((b.tv_sec - a.tv_sec) * 1000 + (b.tv_nsec - a.tv_nsec) / 1000000 < 2000);
	close(other);
	CHECK(put_new("lock released") == FLIP_WRITE_OK);
	other = open(root, O_RDONLY | O_DIRECTORY); CHECK(!flock(other, LOCK_EX | LOCK_NB)); close(other);   /* and ours is not left held */
	/* a directory we may not write to */
	if (geteuid()) {
		CHECK(!chmod(root, 0500)); errno = 0;
		CHECK(put_new("read-only directory") == FLIP_WRITE_FAILED && errno == EACCES && is(target, "lock released"));
		CHECK(!chmod(root, 0700));
	}
}

/* Several processes replacing one file while it is read: a reader only ever sees one complete value. */
static void concurrent_writers(void)
{
	plan_clear(); put(target, "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", 0600);
	pid_t child[4];
	for (int c = 0; c < 4; c++) if (!(child[c] = fork())) {
		char text[41]; memset(text, 'A' + c, 40); text[40] = 0;
		for (int i = 0; i < 300; i++) if (flip_write_file(target, text, 40, 0600) == FLIP_WRITE_FAILED && errno != EBUSY) _exit(1);
		_exit(0);
	}
	int torn = 0, done = 0, status;
	while (done < 4) {
		char buffer[64]; int fd = open(target, O_RDONLY);
		if (fd >= 0) {
			ssize_t n = read(fd, buffer, sizeof buffer); close(fd);
			if (n != 40) torn++; else for (int i = 1; i < 40; i++) if (buffer[i] != buffer[0]) { torn++; break; }
		} else torn++;
		pid_t p = waitpid(-1, &status, WNOHANG);
		if (p > 0) { done++; if (!WIFEXITED(status) || WEXITSTATUS(status)) torn++; }
	}
	CHECK(torn == 0 && entries() == 1);
}

static void preserved_metadata(void)
{
    plan_clear();put(target,"08",06750);struct stat before,after;
    CHECK(!stat(target,&before));
    CHECK(flip_rewrite_file(target,"12",2)==FLIP_WRITE_OK && is(target,"12"));
    CHECK(!stat(target,&after) && after.st_uid==before.st_uid && after.st_gid==before.st_gid && (after.st_mode&07777)==(before.st_mode&07777));
    CHECK(calls[T_FCHOWN]==1 && entries()==1);
    if(!geteuid()){
        CHECK(!chown(target,1001,1001) && !chmod(target,0644));
        CHECK(flip_rewrite_file(target,"00",2)==FLIP_WRITE_OK && !stat(target,&after));
        CHECK(after.st_uid==1001 && after.st_gid==1001 && (after.st_mode&07777)==0644);
    }
    for(int kind=T_FCHOWN;kind<=T_FCHMOD;kind++){
        plan_clear();unlink(target);put(target,"kept",0640);int fds=open_fds();
        plan(kind,1,EPERM);errno=0;
        CHECK(flip_rewrite_file(target,"changed",7)==FLIP_WRITE_FAILED && errno==EPERM && is(target,"kept"));
        plan_clear();CHECK(mode_of(target)==0640 && entries()==1 && open_fds()==fds);
    }
    plan(T_FSYNC,2,EIO);errno=0;
    CHECK(flip_rewrite_file(target,"new",3)==FLIP_WRITE_UNCONFIRMED && errno==EIO && is(target,"new") && mode_of(target)==0640);
    plan_clear();unlink(target);errno=0;
    CHECK(flip_rewrite_file(target,"not-created",11)==FLIP_WRITE_FAILED && errno==ENOENT && entries()==0);
    put(at("elsewhere"),"protected",0600);CHECK(!symlink(at("elsewhere"),target));errno=0;
    CHECK(flip_rewrite_file(target,"no",2)==FLIP_WRITE_FAILED && errno==ELOOP && is(at("elsewhere"),"protected"));
    unlink(target);unlink(at("elsewhere"));
}

/* A new file that must belong to someone else (CXP_SBP: radio, as stock creates it): the owner is set on the
 * staging file before any byte, so a refused owner publishes nothing and a granted one is never seen otherwise. */
static void owned_creation(void)
{
    struct stat st;
    plan_clear();unlink(target);
    CHECK(flip_write_file_owned(target,"08",2,0644,getuid(),getgid())==FLIP_WRITE_OK && is(target,"08"));
    CHECK(!stat(target,&st) && st.st_uid==getuid() && st.st_gid==getgid() && mode_of(target)==0644 && calls[T_FCHOWN]==1);
    plan_clear();
    CHECK(flip_write_file_owned(target,"12",2,0600,(uid_t)-1,(gid_t)-1)==FLIP_WRITE_OK && is(target,"12") && calls[T_FCHOWN]==0);
    for(int existing=0;existing<2;existing++){
        plan_clear();unlink(target);if(existing)put(target,"kept",0640);
        int before=entries(),fds=open_fds();
        plan(T_FCHOWN,1,EPERM);errno=0;
        CHECK(flip_write_file_owned(target,"00",2,0644,getuid(),getgid())==FLIP_WRITE_FAILED && errno==EPERM);
        plan_clear();
        CHECK(entries()==before && open_fds()==fds && (existing ? is(target,"kept") && mode_of(target)==0640 : access(target,F_OK)!=0));
    }
    plan_clear();unlink(target);
    if(!geteuid()){
        CHECK(flip_write_file_owned(target,"07",2,0644,1001,1001)==FLIP_WRITE_OK && !stat(target,&st));
        CHECK(st.st_uid==1001 && st.st_gid==1001 && mode_of(target)==0644 && is(target,"07"));
    } else if(getuid()!=1001){
        errno=0;                                       /* the kernel's own refusal: nothing is published */
        CHECK(flip_write_file_owned(target,"07",2,0644,1001,1001)==FLIP_WRITE_FAILED && errno==EPERM && access(target,F_OK)!=0);
        CHECK(entries()==0);
    }
    unlink(target);
}

/* The opt-in API shares every old fault/ownership test; only its admission bound differs. */
static void explicit_limits(void)
{
    plan_clear();CHECK(FLIP_WRITE_MAX==1048576);put(target,"kept",0600);
    char *big=malloc(FLIP_WRITE_MAX+1);CHECK(big!=NULL);if(!big)return;
    memset(big,'x',FLIP_WRITE_MAX+1);struct stat st;int before=open_fds();
    CHECK(flip_write_file(target,big,FLIP_WRITE_MAX+1,0600)==FLIP_WRITE_FAILED&&errno==EFBIG&&is(target,"kept"));
    CHECK(flip_write_file_limited(target,big,FLIP_WRITE_MAX+1,0600,2*FLIP_WRITE_MAX)==FLIP_WRITE_OK);
    CHECK(!stat(target,&st)&&st.st_size==FLIP_WRITE_MAX+1&&mode_of(target)==0600);
    plan_clear();CHECK(flip_write_file_limited((void*)1,(void*)1,0,0600,0)==FLIP_WRITE_FAILED&&errno==EINVAL&&calls[T_OPEN]==0);
    CHECK(flip_write_file_limited((void*)1,(void*)1,0,0600,FLIP_WRITE_EXPLICIT_MAX+1)==FLIP_WRITE_FAILED&&errno==EINVAL&&calls[T_OPEN]==0);
    CHECK(flip_write_file_limited(target,(void*)1,FLIP_WRITE_EXPLICIT_MAX+1,0600,FLIP_WRITE_EXPLICIT_MAX)==FLIP_WRITE_FAILED&&errno==EFBIG&&calls[T_OPEN]==0);
    put(target,"kept",0600);plan_clear();write_zero=1;
    CHECK(flip_write_file_limited(target,"new",3,0600,2*FLIP_WRITE_MAX)==FLIP_WRITE_FAILED&&errno==EIO&&is(target,"kept")&&entries()==1);
    plan(T_FSYNC,2,EIO);
    CHECK(flip_write_file_limited(target,"new",3,0600,2*FLIP_WRITE_MAX)==FLIP_WRITE_UNCONFIRMED&&errno==EIO&&is(target,"new"));
    plan_clear();CHECK(open_fds()==before&&entries()==1);free(big);
}

/* flip_write_sweep: every leftover staging file goes, nothing else (the setting, a staging-like directory or link, a
 * file that only looks similar), never while another writer holds the directory. */
static void sweep(void)
{
	plan_clear(); put(target, "current", 0600);
	char a_[400], b_[400], c_[400], d_[400], e_[400];
	snprintf(a_, sizeof a_, "%s", at(".setting.flipw")); snprintf(b_, sizeof b_, "%s", at(".other.flipw"));
	snprintf(c_, sizeof c_, "%s", at(".linked.flipw")); snprintf(d_, sizeof d_, "%s", at(".dir.flipw"));
	snprintf(e_, sizeof e_, "%s", at("plain.flipw"));
	put(a_, "half", 0600); put(b_, "half", 0600); put(e_, "a file of that name, not a staging one", 0600);
	put(at("victim"), "must survive", 0600); CHECK(!symlink(at("victim"), c_)); CHECK(!mkdir(d_, 0700));
	int other = open(root, O_RDONLY | O_DIRECTORY); CHECK(other >= 0 && !flock(other, LOCK_EX));
	errno = 0; CHECK(flip_write_sweep(root) == -1 && errno == EBUSY && !access(a_, F_OK));   /* a writer is at work */
	close(other);
	CHECK(flip_write_sweep(root) == 2 && access(a_, F_OK) && access(b_, F_OK));
	CHECK(is(target, "current") && is(at("victim"), "must survive") && is(e_, "a file of that name, not a staging one"));
	struct stat st; CHECK(!lstat(c_, &st) && S_ISLNK(st.st_mode) && !lstat(d_, &st) && S_ISDIR(st.st_mode));
	CHECK(flip_write_sweep(root) == 0);
	errno = 0; CHECK(flip_write_sweep(at("absent")) == -1 && errno == ENOENT);
	unlink(c_); rmdir(d_); unlink(e_); unlink(at("victim"));
}

int main(void)
{
	snprintf(root, sizeof root, "%s/flip-write-XXXXXX", getenv("TMPDIR") ? getenv("TMPDIR") : "/tmp");
	if (!mkdtemp(root)) { perror("mkdtemp"); return 2; }
	snprintf(target, sizeof target, "%s/setting", root);
	int fds = open_fds();
	basics(); unlink(target);
	failures_before_publication(); unlink(target);
	failure_after_publication(); unlink(target);
	interrupted_and_short_calls(); unlink(target);
	targets_that_are_not_ours_to_replace();
	leftovers_and_locking(); unlink(target);
	concurrent_writers(); unlink(target);
	preserved_metadata();
	owned_creation();
	explicit_limits(); unlink(target);
	sweep(); unlink(target);
	CHECK(entries() == 0 && open_fds() == fds);
	rmdir(root);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
