/* flip_read_setting.h: the text reader the interface uses for names and the integer reader built on it. */
#include "flip_read_setting.h"
#include <stdio.h>

static int failed;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); failed++; } } while (0)

static void put(const char *path, const char *text) { FILE *f = fopen(path, "w"); fputs(text, f); fclose(f); }

int main(void)
{
    char dir[] = "/tmp/flip-read-setting.XXXXXX", path[64], out[16];
    if (!mkdtemp(dir)) return 1;
    snprintf(path, sizeof path, "%s/s", dir);
    put(path, "Success\n");     CHECK(flip_read_setting_text(path, out, sizeof out) && !strcmp(out, "Success"));
    put(path, " 7 \n");         CHECK(flip_read_setting_int(path, -1) == 7);
    put(path, "7x\n");          CHECK(flip_read_setting_int(path, -1) == -1);
    put(path, "\n");            CHECK(!flip_read_setting_text(path, out, sizeof out) && !out[0]);
    put(path, "averyveryverylongname\n"); CHECK(!flip_read_setting_text(path, out, sizeof out) && !out[0]);
    { FILE *f = fopen(path, "w"); fwrite("27\0", 1, 3, f); fclose(f); }   /* corrupt: a NUL inside */
    CHECK(flip_read_setting_int(path, 70) == 70 && !flip_read_setting_text(path, out, sizeof out));
    put(path, "-2147483648");   CHECK(flip_read_setting_int(path, 1) == -2147483647 - 1);
    put(path, "2147483648");    CHECK(flip_read_setting_int(path, 1) == 1);
    unlink(path);               CHECK(!flip_read_setting_text(path, out, sizeof out) && flip_read_setting_int(path, 5) == 5);
    rmdir(dir);
    printf("%s\n", failed ? "FAILED" : "flip_read_setting: all checks passed");
    return failed != 0;
}
