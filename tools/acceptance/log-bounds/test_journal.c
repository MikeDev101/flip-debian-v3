/* Host checks of the bounded radio event journal (build/tools/flip-journal.h), built with ASan+UBSan:
 *     test_journal DIR                     every check below, in DIR (empty)
 *     test_journal append PATH TAG COUNT   COUNT records "TAG <n>" (the interoperability writer of test_log_bounds.py)
 *     test_journal record PATH LINE        the one record LINE, as the radio adapter writes it
 * FLIP_JOURNAL_LIMIT is set small on the command line so that rotation happens within a few records. */
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
/* Faults in the writer's own flock(2) and write(2) only: the macros reach just the header below (every system
 * header it needs is included above). lock_fault: the errno flock fails with. lock_opened: a pipe told when the
 * writer has opened the journal and is about to wait for its lock. short_fault 1: the first write stops after 12
 * bytes and the next one fails with ENOSPC; 2: the first write stops after 12 bytes, the rest goes in. */
static int lock_fault, lock_opened = -1, short_fault;
static int faulty_flock(int fd, int operation)
{
    if (lock_fault) { errno = lock_fault; return -1; }
    if (lock_opened >= 0) { int told = write(lock_opened, "!", 1) == 1; close(lock_opened); lock_opened = -1; (void)told; }
    return flock(fd, operation);
}
static ssize_t faulty_write(int fd, const void *data, size_t size)
{
    if (short_fault == 3) { short_fault = 0; errno = ENOSPC; return -1; }
    if (short_fault) { short_fault = short_fault == 1 ? 3 : 0; return write(fd, data, size > 12 ? 12 : size); }
    return write(fd, data, size);
}
#define flock faulty_flock
#define write faulty_write
#include "../../../build/tools/flip-journal.h"
#undef flock
#undef write
#include <signal.h>
#include <stdlib.h>
#include <sys/wait.h>

static int failures, checks;
#define CHECK(c) do { checks++; if (!(c)) { failures++; fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #c); } } while (0)

static long file_size(const char *path)
{
    struct stat st;
    return stat(path, &st) ? -1 : (long)st.st_size;
}
static unsigned file_mode(const char *path)
{
    struct stat st;
    return stat(path, &st) ? 0 : st.st_mode & 07777;
}
static char *slurp(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) { char *empty = calloc(1, 1); return empty; }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    char *text = calloc(1, (size_t)n + 1);
    if (text && fread(text, 1, (size_t)n, f) != (size_t)n) text[0] = 0;
    fclose(f);
    return text;
}
/* Every line of PATH.1 then PATH: "<digits> TAG <n>"; counts each n of TAG in seen[] and checks the form. */
static int tally(const char *path, const char *tag, int *seen, int count)
{
    char retired[PATH_MAX + 4]; snprintf(retired, sizeof retired, "%s.1", path);
    const char *files[2] = {retired, path};
    int malformed = 0;
    for (int i = 0; i < 2; i++) {
        char *text = slurp(files[i]);
        for (char *line = text, *end; *line; line = end + 1) {
            end = strchr(line, '\n');
            if (!end) { malformed++; break; }
            *end = 0;
            char word[64]; int n = -1, used = 0; long long when;
            if (sscanf(line, "%lld %63s %d%n", &when, word, &n, &used) != 3 || line[used] || strcmp(word, tag) ||
                n < 0 || n >= count) malformed++;
            else seen[n]++;
        }
        free(text);
    }
    return malformed;
}
static void append_many(const char *path, const char *tag, int from, int count)
{
    char line[64];
    for (int i = from; i < from + count; i++) {
        snprintf(line, sizeof line, "%s %d", tag, i);
        if (flip_journal_append(path, line)) { fprintf(stderr, "append failed: %s\n", strerror(errno)); exit(3); }
    }
}

int main(int argc, char **argv)
{
    if (argc == 5 && !strcmp(argv[1], "append")) { append_many(argv[2], argv[3], 0, atoi(argv[4])); return 0; }
    if (argc == 4 && !strcmp(argv[1], "record")) return flip_journal_append(argv[2], argv[3]) ? 3 : 0;
    if (argc != 2) return 2;
    char path[PATH_MAX], retired[PATH_MAX + 4];
    snprintf(path, sizeof path, "%s/events", argv[1]);
    snprintf(retired, sizeof retired, "%s.1", path);

    /* 1. A new journal is private, each record is one whole line, and the bound holds for both files. */
    umask(022);
    CHECK(!flip_journal_append(path, "first"));
    CHECK(file_mode(path) == 0640);
    char *text = slurp(path);
    long long when; char word[16]; int used = 0;
    CHECK(sscanf(text, "%lld %15s\n%n", &when, word, &used) == 2 && !strcmp(word, "first") && text[used] == 0);
    CHECK(when > 1600000000 && when <= (long long)time(NULL));
    free(text);
    unlink(path);
    int seen[4096] = {0};
    append_many(path, "seq", 0, 400);                       /* well past FLIP_JOURNAL_LIMIT: rotated at least once */
    CHECK(file_size(path) > 0 && file_size(path) <= FLIP_JOURNAL_LIMIT);
    CHECK(file_size(retired) > 0 && file_size(retired) <= FLIP_JOURNAL_LIMIT);
    CHECK(file_mode(retired) == 0640);
    CHECK(!tally(path, "seq", seen, 400));
    /* The newest records are all there, in one continuous run ending with the last one; nothing in between lost. */
    int newest = 399; while (newest >= 0 && seen[newest] == 1) newest--;
    for (int i = 0; i <= newest; i++) CHECK(seen[i] == 0);
    CHECK(399 - newest >= FLIP_JOURNAL_LIMIT / 40);         /* at least one full journal of records kept */
    unlink(path); unlink(retired);

    /* 2. A legacy journal made under the old umask (0644) is narrowed by the next writer. */
    int legacy = open(path, O_WRONLY | O_CREAT, 0644); CHECK(legacy >= 0); fchmod(legacy, 0644); close(legacy);
    CHECK(!flip_journal_append(path, "narrowed"));
    CHECK(file_mode(path) == 0640);
    unlink(path);
    /*    One made private (0600, the rule until 2026-11-22) is opened to its group, radio: the GUI, the dialer, reads it. */
    legacy = open(path, O_WRONLY | O_CREAT, 0600); CHECK(legacy >= 0); fchmod(legacy, 0600); close(legacy);
    CHECK(!flip_journal_append(path, "widened for the group"));
    CHECK(file_mode(path) == 0640);
    unlink(path);
    /*    A full one is narrowed before it is retired: PATH.1 is never left readable by others. */
    legacy = open(path, O_WRONLY | O_CREAT, 0644); CHECK(legacy >= 0); fchmod(legacy, 0644);
    int filled = 0;
    while (filled < FLIP_JOURNAL_LIMIT && write(legacy, "123 legacy line\n", 16) == 16) filled += 16;
    CHECK(filled == FLIP_JOURNAL_LIMIT); close(legacy);
    CHECK(!flip_journal_append(path, "after the full legacy journal"));
    CHECK(file_mode(retired) == 0640 && file_size(retired) == FLIP_JOURNAL_LIMIT);
    CHECK(file_mode(path) == 0640 && file_size(path) > 0 && file_size(path) < 64);
    unlink(path); unlink(retired);

    /* 3. A power cut between the rename and the next record leaves only PATH.1: the next writer starts PATH and
     *    leaves PATH.1 (still unread by a reader) as it is. */
    append_many(path, "cut", 0, 3);
    CHECK(!rename(path, retired));
    char *before = slurp(retired);
    CHECK(!flip_journal_append(path, "cut 3"));
    char *after = slurp(retired);
    CHECK(!strcmp(before, after));
    free(before); free(after);
    memset(seen, 0, sizeof seen);
    CHECK(!tally(path, "cut", seen, 4));
    for (int i = 0; i < 4; i++) CHECK(seen[i] == 1);
    unlink(path); unlink(retired);

    /* 4. Never through a link, never into something that is not a file. */
    char target[PATH_MAX + 16]; snprintf(target, sizeof target, "%s/elsewhere", argv[1]);
    int t = open(target, O_WRONLY | O_CREAT, 0600); close(t);
    CHECK(!symlink(target, path));
    CHECK(flip_journal_append(path, "through a link") == -1);
    CHECK(file_size(target) == 0);
    unlink(path); unlink(target);
    CHECK(!mkfifo(path, 0600));
    CHECK(flip_journal_append(path, "into a fifo") == -1);
    unlink(path);

    /* 5. An over-long line is cut but still one record ending with a newline. */
    char *huge = malloc(5000); memset(huge, 'x', 4999); huge[4999] = 0;
    CHECK(!flip_journal_append(path, huge));
    CHECK(file_size(path) == FLIP_JOURNAL_RECORD - 1);
    text = slurp(path); CHECK(text[strlen(text) - 1] == '\n' && strchr(text, '\n') == text + strlen(text) - 1);
    free(text); free(huge);
    unlink(path);

    /* 6. Concurrent writers (processes and, inside each, the same path opened again): every record is whole and
     *    appears exactly once while at most one rotation can have happened. A writer that waited on the lock of
     *    a journal another one retired must not append to it or retire PATH a second time. Repeated, because the
     *    interleaving that loses records (two rotations of the same journal) needs the waiting writer. */
    enum { WRITERS = 8, EACH = 24 };
    int rounds_bad = 0;
    for (int round = 0; round < 40; round++) {
        unlink(path); unlink(retired);
        /* Fill the journal to just under its bound, so that the writers below rotate it exactly once. */
        int filler = 0; char line[32];
        while (file_size(path) < 0 || file_size(path) < FLIP_JOURNAL_LIMIT - 64) {
            snprintf(line, sizeof line, "fill %d", filler++);
            flip_journal_append(path, line);
        }
        pid_t children[WRITERS];
        for (int w = 0; w < WRITERS; w++) {
            children[w] = fork();
            if (!children[w]) { append_many(path, "race", w * EACH, EACH); _exit(0); }
        }
        int status, ok = 1;
        for (int w = 0; w < WRITERS; w++) { waitpid(children[w], &status, 0); ok &= WIFEXITED(status) && !WEXITSTATUS(status); }
        CHECK(ok);
        int race[WRITERS * EACH] = {0};
        char *files[2] = {slurp(retired), slurp(path)};
        int malformed = 0;
        for (int i = 0; i < 2; i++) {
            for (char *l = files[i], *end; *l; l = end + 1) {
                end = strchr(l, '\n'); if (!end) { malformed++; break; } *end = 0;
                int n, u = 0; char w2[16];
                if (sscanf(l, "%lld %15s %d%n", &when, w2, &n, &u) != 3 || l[u]) malformed++;
                else if (!strcmp(w2, "race") && n >= 0 && n < WRITERS * EACH) race[n]++;
                else if (strcmp(w2, "fill")) malformed++;
            }
            free(files[i]);
        }
        int bad = malformed;
        for (int i = 0; i < WRITERS * EACH; i++) bad += race[i] != 1;
        bad += file_size(path) > FLIP_JOURNAL_LIMIT || file_size(retired) > FLIP_JOURNAL_LIMIT;
        rounds_bad += bad != 0;
    }
    CHECK(rounds_bad == 0);
    if (rounds_bad) fprintf(stderr, "%d of 40 concurrent rounds lost, doubled or broke records\n", rounds_bad);
    unlink(path); unlink(retired);

    /* 6b. The same, without depending on timing: a writer that opened a full journal and waited for its lock while
     *     another one retired it and started the new journal appends to the new one; it neither writes to nor
     *     retires a second time what is now PATH.1 (which would replace the retired journal by the new one). */
    int full = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600); CHECK(full >= 0);
    filled = 0;
    while (filled < FLIP_JOURNAL_LIMIT && write(full, "123 fill line 0\n", 16) == 16) filled += 16;
    CHECK(filled == FLIP_JOURNAL_LIMIT && !flock(full, LOCK_EX));
    char *retired_text = slurp(path);
    int told[2]; CHECK(!pipe(told));
    pid_t waiter = fork();
    if (!waiter) { close(full); close(told[0]); lock_opened = told[1]; _exit(flip_journal_append(path, "late 0") ? 3 : 0); }
    close(told[1]);
    char byte; CHECK(read(told[0], &byte, 1) == 1); close(told[0]);
    CHECK(!rename(path, retired));                              /* this writer retires the journal ... */
    CHECK(!flip_journal_append(path, "new 0"));                 /* ... and starts the new one */
    close(full);                                                /* the waiter takes the old journal's lock now */
    int waited; CHECK(waitpid(waiter, &waited, 0) == waiter && WIFEXITED(waited) && !WEXITSTATUS(waited));
    char *retired_now = slurp(retired);
    CHECK(!strcmp(retired_text, retired_now));
    free(retired_text); free(retired_now);
    text = slurp(path);                                         /* PATH holds "new 0" then "late 0", nothing else */
    int late = 0; used = 0;
    CHECK(sscanf(text, "%lld new 0\n%n", &when, &used) == 1 && used > 0 &&
          sscanf(text + used, "%lld late 0\n%n", &when, &late) == 1 && late > 0 && !text[used + late]);
    free(text);
    unlink(path); unlink(retired);

    /* 7. A writer that cannot take the lock writes nothing and says so. */
    append_many(path, "locked", 0, 1);
    before = slurp(path);
    lock_fault = EIO;
    CHECK(flip_journal_append(path, "without the lock") == -1 && errno == EIO);
    lock_fault = 0;
    after = slurp(path);
    CHECK(!strcmp(before, after));
    free(before); free(after);
    unlink(path);

    /* 8. Records stay whole. A write that stops short is continued: one whole record. A write that then fails
     *    reports the failure and leaves its prefix; the next record ends that prefix with NUL + newline (a damaged
     *    line every reader drops) and is whole on its own line. A prefix a killed writer left is ended the same
     *    way; a journal that ends with a newline gets no marker. */
    append_many(path, "whole", 0, 1);
    short_fault = 2;
    CHECK(!flip_journal_append(path, "whole 1"));
    CHECK(!short_fault);
    memset(seen, 0, sizeof seen);
    CHECK(!tally(path, "whole", seen, 2) && seen[0] == 1 && seen[1] == 1);
    long good = file_size(path);
    short_fault = 1;
    CHECK(flip_journal_append(path, "whole 2 never complete") == -1 && errno == ENOSPC);
    CHECK(!short_fault && file_size(path) == good + 12);
    CHECK(!flip_journal_append(path, "whole 3"));
    int raw = open(path, O_WRONLY | O_APPEND);                  /* a writer killed mid-record */
    CHECK(raw >= 0 && write(raw, "123 whole", 9) == 9); close(raw);
    CHECK(!flip_journal_append(path, "whole 4"));
    long total = file_size(path);
    char *bytes = calloc(1, (size_t)total + 1);
    FILE *in = fopen(path, "rb"); CHECK(in && fread(bytes, 1, (size_t)total, in) == (size_t)total); if (in) fclose(in);
    int lines = 0, damaged = 0, wanted[5] = {0};
    for (char *l = bytes, *end; l < bytes + total; l = end + 1) {
        end = memchr(l, '\n', (size_t)(bytes + total - l));
        if (!end) { lines = -100; break; }
        lines++;
        if (memchr(l, 0, (size_t)(end - l))) { damaged++; CHECK(end[-1] == 0); continue; }
        int n = -1, u = 0;
        if (sscanf(l, "%lld whole %d%n", &when, &n, &u) == 2 && l + u == end && n >= 0 && n < 5) wanted[n]++;
    }
    CHECK(lines == 6 && damaged == 2);
    CHECK(wanted[0] == 1 && wanted[1] == 1 && wanted[2] == 0 && wanted[3] == 1 && wanted[4] == 1);
    free(bytes);
    unlink(path);

    printf("%d checks, %d failed\n", checks, failures);
    return failures != 0;
}
