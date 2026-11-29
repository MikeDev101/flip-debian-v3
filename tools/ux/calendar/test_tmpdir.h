/* Shared fixture-only temporary root: host /tmp by default, persistent private
 * phone-run data directory when explicitly selected by phone_check.py. */
#ifndef FLIP_CAL_TEST_TMPDIR_H
#define FLIP_CAL_TEST_TMPDIR_H
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <limits.h>
enum { CAL_TEST_DIRECTORY_CAP = 256 };
static char *calendar_test_directory(char out[CAL_TEST_DIRECTORY_CAP],const char *name)
{
    const char *base=getenv("CAL_TEST_TMPDIR");
    if(!base||!base[0])base="/tmp";
    int n=snprintf(out,CAL_TEST_DIRECTORY_CAP,"%s/%s-XXXXXX",base,name);
    if(n<0||n>=CAL_TEST_DIRECTORY_CAP){errno=ENAMETOOLONG;return NULL;}
    return mkdtemp(out);
}
#endif
