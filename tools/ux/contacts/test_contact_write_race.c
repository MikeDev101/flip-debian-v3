#define _POSIX_C_SOURCE 200809L
#include "contacts.h"
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static fc_book *other;
static int other_result, other_error;
static bool inject;

int __real_rename(const char *source, const char *target);

int __wrap_rename(const char *source, const char *target)
{
    if (inject) {
        inject = false;
        other_result = fc_save(other);
        other_error = errno;
    }
    return __real_rename(source, target);
}

int main(void)
{
    char dir[] = "/tmp/flip-contact-write.XXXXXX";
    assert(mkdtemp(dir));
    char path[128];
    assert(snprintf(path, sizeof path, "%s/contacts", dir) > 0);
    fc_book *first = fc_open(path);
    other = fc_open(path);
    const fc_contact alice = {.name = "Alice"};
    const fc_contact casey = {.name = "Casey"};
    assert(first && other && fc_add(first, &alice) && fc_add(other, &casey));
    inject = true;
    assert(fc_save(first) == 0);
    bool protected_write = other_result < 0 && other_error == EBUSY;
    bool stale = fc_save(other) < 0 && errno == ESTALE;
    fc_close(first);
    fc_close(other);
    other = fc_open(path);
    assert(other && fc_count(other) == 1 && fc_add(other, &casey) && fc_save(other) == 0);
    fc_close(other);
    assert(unlink(path) == 0 && rmdir(dir) == 0);
    assert(protected_write && stale);
    puts("Contacts writer compare and publication: OK");
}
