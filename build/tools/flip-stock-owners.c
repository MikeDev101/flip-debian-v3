// flip-stock-owners: apply stock init's owners and modes for kernel files (/usr/share/flip/stock-owners, generated
// from the stock images by tools/platform/privileges/stock-owners.py; docs/platform/privileges.md). Run by
// /etc/init.d/flip-hw and flip-android before any vendor daemon starts, and by flip-binder for /dev/binderfs. In C,
// not Python: the stage-1 bring-up root (base packages only) runs flip-hw too.
//
// A path this kernel does not have is skipped, and one the kernel will not change (EPERM for root: e.g. the tracefs
// mount point) is counted as refused, as stock init logs and passes both; the outcome goes to /run/flip/stock-owners
// ("applied N absent N refused N failed N") for the regression check. Exit 1 only when something failed.
//
//   flip-stock-owners [PATH]   only the rows at or under PATH, with their outcome in /run/flip/stock-owners.NAME
//                              (NAME: PATH's last part)
//   FLIP_ROOT (host tests: a tree in place of /)     FLIP_STOCK_OWNERS (the table)
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include "flip-run-file.h"
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* "-" or a number: -1 for "-" (unchanged), -2 for anything else */
static long field(const char *text, int base)
{
	if (!strcmp(text, "-")) return -1;
	char *end; errno = 0;
	long value = strtol(text, &end, base);
	return errno || end == text || *end || value < 0 ? -2 : value;
}

int main(int argc, char **argv)
{
	const char *root = getenv("FLIP_ROOT") ? getenv("FLIP_ROOT") : "";
	char table_path[PATH_MAX];
	int n = getenv("FLIP_STOCK_OWNERS") ? snprintf(table_path, sizeof table_path, "%s", getenv("FLIP_STOCK_OWNERS"))
		: snprintf(table_path, sizeof table_path, "%s/usr/share/flip/stock-owners", root);
	if (n < 0 || n >= (int)sizeof table_path) { fputs("flip-stock-owners: table path too long\n", stderr); return 1; }
	char under[PATH_MAX] = "";
	if (argc > 1) {
		n = snprintf(under, sizeof under, "%s", argv[1]);
		if (n < 0 || n >= (int)sizeof under) { fputs("flip-stock-owners: path too long\n", stderr); return 1; }
		for (size_t n = strlen(under); n > 1 && under[n - 1] == '/'; n--) under[n - 1] = 0;
	}
	FILE *table = fopen(table_path, "re");
	if (!table) { fprintf(stderr, "flip-stock-owners: %s: %s\n", table_path, strerror(errno)); return 1; }
	unsigned applied = 0, absent = 0, refused = 0, failed = 0;
	char line[4096];
	while (fgets(line, sizeof line, table)) {
		if (line[0] == '#' || line[0] == '\n') continue;
		line[strcspn(line, "\n")] = 0;
		char *fields[4], *save = NULL, *word = strtok_r(line, "\t", &save);
		int count = 0;
		for (; word && count < 4; word = strtok_r(NULL, "\t", &save)) fields[count++] = word;
		if (count < 4) { failed++; fprintf(stderr, "flip-stock-owners: a row of %s is malformed\n", table_path); continue; }
		const char *path = fields[0];
		size_t length = strlen(under);
		if (length && strcmp(path, under) && (strncmp(path, under, length) || path[length] != '/')) continue;
		long uid = field(fields[1], 10), gid = field(fields[2], 10), mode = field(fields[3], 8);
		if (uid == -2 || gid == -2 || mode == -2 || mode > 07777) {
			failed++; fprintf(stderr, "flip-stock-owners: %s: malformed row\n", path); continue;
		}
		char target[PATH_MAX];
		if (snprintf(target, sizeof target, "%s%s", root, path) >= (int)sizeof target) { failed++; continue; }
		int result = 0;
		if (uid != -1 || gid != -1) result = chown(target, (uid_t)uid, (gid_t)gid);
		if (!result && mode != -1) result = chmod(target, (mode_t)mode);
		if (!result) applied++;
		else if (errno == ENOENT) absent++;
		else if (errno == EPERM) {             /* root refused: the kernel's no (EACCES would be ours to fix) */
			refused++; fprintf(stderr, "flip-stock-owners: %s: refused by the kernel\n", path);
		} else { failed++; fprintf(stderr, "flip-stock-owners: %s: %s\n", path, strerror(errno)); }
	}
	fclose(table);
	char outcome[PATH_MAX];
	const char *name = strrchr(under, '/');
	if (snprintf(outcome, sizeof outcome, "%s/run", root) < (int)sizeof outcome) mkdir(outcome, 0755);
	if (snprintf(outcome, sizeof outcome, "%s/run/flip", root) < (int)sizeof outcome) mkdir(outcome, 0755);
	n = snprintf(outcome, sizeof outcome, "%s/run/flip/stock-owners%s%s", root, under[0] ? "." : "", under[0] ? (name ? name + 1 : under) : "");
	/* /run/flip is the radio's folder too (group radio may create names there): the outcome is root's own file,
	 * never written through a link (flip-run-file.h) */
	int fd = n < 0 || n >= (int)sizeof outcome ? -1 : flip_run_open(outcome, O_WRONLY | O_TRUNC | O_CLOEXEC, 0644);
	FILE *out = fd < 0 ? NULL : fdopen(fd, "we");
	if (fd >= 0 && !out) close(fd);
	if (!out || fprintf(out, "applied %u absent %u refused %u failed %u\n", applied, absent, refused, failed) < 0 || fclose(out)) {
		fprintf(stderr, "flip-stock-owners: %s: not written\n", outcome); return 1;
	}
	return failed ? 1 : 0;
}
