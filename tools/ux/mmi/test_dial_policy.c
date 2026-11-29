/* cc -std=c11 -Wall -Wextra -fsanitize=address,undefined -o t test_dial_policy.c dial_policy.c mmi.c && ./t
 * (tools/test-all.sh dial-policy). With arguments "dump FILE": prints the loaded policy, one list per line,
 * or "error", for the round trip with the publisher (test_dial_policy_publish.py). Works in a temporary
 * directory of its own; nothing outside it is touched. */
#define _GNU_SOURCE
#include "dial_policy.h"
#include "mmi.h"

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int checks, fails;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

static char directory[] = "/tmp/dial-policy-XXXXXX", path[64];
static struct dial_policy policy;

static void put(const char *content, size_t size)
{
	unlink(path);
	int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
	if (fd < 0 || write(fd, content, size) != (ssize_t)size || close(fd)) { perror("fixture"); exit(2); }
}
static int load(const char *content) { put(content, strlen(content)); return dial_policy_load(path, &policy); }
static int empty(void) { return !policy.two_digit[0] && !policy.feature_codes[0]; }
static int count(const char *const *list) { int n = 0; while (list[n]) n++; return n; }
/* Every refusal must also leave nothing usable behind. */
#define REFUSED(content) do { memset(&policy, 0x55, sizeof policy); CHECK(load(content) == -1); CHECK(empty()); } while (0)

int main(int argc, char **argv)
{
	if (argc == 3 && !strcmp(argv[1], "dump")) {
		if (dial_policy_load(argv[2], &policy)) { puts("error"); return 1; }
		for (int list = 0; list < 2; list++) {
			const char *const *items = list ? policy.feature_codes : policy.two_digit;
			for (int i = 0; items[i]; i++) printf("%s%s", i ? " " : "", items[i]);
			putchar('\n');
		}
		return 0;
	}
	if (!mkdtemp(directory)) { perror("mkdtemp"); return 2; }
	snprintf(path, sizeof path, "%s/dial-policy", directory);

	/* The framework default: two empty lists, explicitly published, is a policy. */
	CHECK(load("flip-dial-policy 1\ntwo 0\nfac 0\nend\n") == 0 && empty());

	/* A carrier with both lists. */
	CHECK(load("flip-dial-policy 1\ntwo 3\n*2\n#9\n0\nfac 2\n23\n230\nend\n") == 0);
	CHECK(count(policy.two_digit) == 3 && !strcmp(policy.two_digit[0], "*2") && !strcmp(policy.two_digit[1], "#9") && !strcmp(policy.two_digit[2], "0"));
	CHECK(count(policy.feature_codes) == 2 && !strcmp(policy.feature_codes[0], "23") && !strcmp(policy.feature_codes[1], "230"));
	CHECK(policy.two_digit[0] >= policy.text && policy.two_digit[0] < policy.text + sizeof policy.text);   /* caller-owned storage */

	/* It plugs straight into the classifier's context: "92" is an ordinary number only where the carrier says so. */
	{
		struct mmi m; struct mmi_context context = {0};
		CHECK(load("flip-dial-policy 1\ntwo 2\n92\n*2\nfac 1\n67\nend\n") == 0);
		context.two_digit_numbers = policy.two_digit; context.feature_access_codes = policy.feature_codes;
		CHECK(mmi_classify("92", &context, &m) == 0 && m.kind == MMI_CALL && !strcmp(m.text, "92"));
		CHECK(mmi_classify("*2", &context, &m) == 0 && m.kind == MMI_CALL);
		CHECK(mmi_classify("93", &context, &m) == 0 && m.kind == MMI_USSD);
		CHECK(mmi_classify("*67#5550100100", &context, &m) == 0 && m.kind == MMI_CALL);          /* feature access code: dialled */
		CHECK(load("flip-dial-policy 1\ntwo 0\nfac 0\nend\n") == 0);
		context.two_digit_numbers = policy.two_digit; context.feature_access_codes = policy.feature_codes;
		CHECK(mmi_classify("92", &context, &m) == 0 && m.kind == MMI_USSD);
	}

	/* The largest lists the format allows. */
	{
		char big[512]; int used = snprintf(big, sizeof big, "flip-dial-policy 1\ntwo %d\n", DIAL_POLICY_TWO_MAX);
		for (int i = 0; i < DIAL_POLICY_TWO_MAX; i++) used += snprintf(big + used, sizeof big - (size_t)used, "%d\n", i % 10);
		used += snprintf(big + used, sizeof big - (size_t)used, "fac %d\n", DIAL_POLICY_FAC_MAX);
		for (int i = 0; i < DIAL_POLICY_FAC_MAX; i++) used += snprintf(big + used, sizeof big - (size_t)used, "%d\n", 10 + i);
		used += snprintf(big + used, sizeof big - (size_t)used, "end\n");
		CHECK(used <= DIAL_POLICY_FILE_MAX);
		CHECK(load(big) == 0 && count(policy.two_digit) == DIAL_POLICY_TWO_MAX && count(policy.feature_codes) == DIAL_POLICY_FAC_MAX);
		CHECK(!strcmp(policy.feature_codes[DIAL_POLICY_FAC_MAX - 1], "25"));
	}

	/* Not a policy: never a part of it is used. */
	REFUSED("");
	REFUSED("\n");
	REFUSED("flip-dial-policy 2\ntwo 0\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1 \ntwo 0\nfac 0\nend\n");
	REFUSED("Flip-dial-policy 1\ntwo 0\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 0\nend");                       /* the last line feed is missing */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 0\nend\n\n");                   /* something follows */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 0\nend\ntwo 1\n92\n");
	REFUSED("flip-dial-policy 1\r\ntwo 0\r\nfac 0\r\nend\r\n");
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 0\n");                          /* cut before "end" */
	REFUSED("flip-dial-policy 1\ntwo 0\n");
	REFUSED("flip-dial-policy 1\nfac 0\ntwo 0\nend\n");                     /* wrong order */
	REFUSED("flip-dial-policy 1\ntwo 2\n92\nfac 0\nend\n");                 /* count says more */
	REFUSED("flip-dial-policy 1\ntwo 1\n92\n93\nfac 0\nend\n");             /* count says fewer */
	REFUSED("flip-dial-policy 1\ntwo 1\n92\nfac 1\nend\n");
	REFUSED("flip-dial-policy 1\ntwo -1\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 01\n9\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 1x\n9\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo  1\n9\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 33\nfac 0\nend\n");                    /* over the limit */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 17\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 100\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo:0\nfac 0\nend\n");                   /* the separator is one space */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac\t0\nend\n");
	{
		/* One entry more than the lists hold, all of them well formed: refused, and nothing written past the lists. */
		char over[512]; int used = snprintf(over, sizeof over, "flip-dial-policy 1\ntwo %d\n", DIAL_POLICY_TWO_MAX + 1);
		for (int i = 0; i <= DIAL_POLICY_TWO_MAX; i++) used += snprintf(over + used, sizeof over - (size_t)used, "%d\n", i % 10);
		snprintf(over + used, sizeof over - (size_t)used, "fac 0\nend\n");
		CHECK(strlen(over) <= DIAL_POLICY_FILE_MAX); REFUSED(over);
		used = snprintf(over, sizeof over, "flip-dial-policy 1\ntwo 0\nfac %d\n", DIAL_POLICY_FAC_MAX + 1);
		for (int i = 0; i <= DIAL_POLICY_FAC_MAX; i++) used += snprintf(over + used, sizeof over - (size_t)used, "%d\n", 10 + i);
		snprintf(over + used, sizeof over - (size_t)used, "end\n");
		CHECK(strlen(over) <= DIAL_POLICY_FILE_MAX); REFUSED(over);
	}
	REFUSED("flip-dial-policy 1\ntwo 1\n\nfac 0\nend\n");                   /* empty entry */
	REFUSED("flip-dial-policy 1\ntwo 1\n921\nfac 0\nend\n");                /* three characters cannot be a two-digit number */
	REFUSED("flip-dial-policy 1\ntwo 1\n9a\nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 1\n9 \nfac 0\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 1\n.*\nfac 0\nend\n");                 /* a pattern is not a number */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 1\n2\nend\n");                  /* a service code has two or three digits */
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 1\n2300\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 1\n*2\nend\n");
	REFUSED("flip-dial-policy 1\ntwo 0\nfac 1\n23 \nend\n");

	/* A NUL byte anywhere, also where the text before it would be a complete policy. */
	{
		static const char nul_inside[] = "flip-dial-policy 1\ntwo 1\n9\0\nfac 0\nend\n";
		static const char nul_after[] = "flip-dial-policy 1\ntwo 0\nfac 0\nend\n\0";
		memset(&policy, 0x55, sizeof policy); put(nul_inside, sizeof nul_inside - 1); CHECK(dial_policy_load(path, &policy) == -1 && empty());
		memset(&policy, 0x55, sizeof policy); put(nul_after, sizeof nul_after - 1); CHECK(dial_policy_load(path, &policy) == -1 && empty());
	}

	/* Too long: one byte over the limit, and far over it. */
	{
		char big[4 * DIAL_POLICY_FILE_MAX]; const char *valid = "flip-dial-policy 1\ntwo 0\nfac 0\nend\n";
		memset(big, '\n', sizeof big); memcpy(big, valid, strlen(valid));
		memset(&policy, 0x55, sizeof policy); put(big, DIAL_POLICY_FILE_MAX + 1); CHECK(dial_policy_load(path, &policy) == -1 && empty());
		memset(&policy, 0x55, sizeof policy); put(big, sizeof big); CHECK(dial_policy_load(path, &policy) == -1 && empty());
	}

	/* Not a regular file of ours: missing, a symbolic link to a perfectly valid policy, a directory, a FIFO. */
	{
		char target[64], link_path[64];
		snprintf(target, sizeof target, "%s/real", directory); snprintf(link_path, sizeof link_path, "%s/link", directory);
		unlink(path);
		memset(&policy, 0x55, sizeof policy); CHECK(dial_policy_load(path, &policy) == -1 && empty());
		memset(&policy, 0x55, sizeof policy); CHECK(dial_policy_load(NULL, &policy) == -1 && empty());
		CHECK(dial_policy_load(path, NULL) == -1);
		CHECK(load("flip-dial-policy 1\ntwo 1\n92\nfac 0\nend\n") == 0);
		CHECK(rename(path, target) == 0 && symlink(target, link_path) == 0);
		CHECK(dial_policy_load(target, &policy) == 0 && count(policy.two_digit) == 1);
		memset(&policy, 0x55, sizeof policy); CHECK(dial_policy_load(link_path, &policy) == -1 && empty());
		memset(&policy, 0x55, sizeof policy); CHECK(dial_policy_load(directory, &policy) == -1 && empty());
		CHECK(mkfifo(path, 0600) == 0);
		memset(&policy, 0x55, sizeof policy); CHECK(dial_policy_load(path, &policy) == -1 && empty());   /* and it does not block */
		unlink(path); unlink(link_path); unlink(target);
	}
	rmdir(directory);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
