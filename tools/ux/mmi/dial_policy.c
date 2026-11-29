/* See dial_policy.h. */
#define _GNU_SOURCE
#include "dial_policy.h"

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* One line starting at *at: returns it NUL-terminated and moves *at behind its line feed; NULL if there is none. */
static char *line(char **at, const char *end)
{
	char *start = *at, *feed = start < end ? memchr(start, '\n', (size_t)(end - start)) : NULL;
	if (!feed) return NULL;
	*feed = 0; *at = feed + 1;
	return start;
}

/* "<word> <count>" with a plain decimal count (no sign, no leading zero, at most two digits) up to maximum. */
static int count_line(const char *text, const char *word, int maximum)
{
	size_t length = strlen(word);
	if (strncmp(text, word, length) || text[length] != ' ') return -1;
	const char *digits = text + length + 1;
	size_t n = strlen(digits);
	if (n < 1 || n > 2 || strspn(digits, "0123456789") != n || (n == 2 && digits[0] == '0')) return -1;
	int value = digits[0] - '0';
	if (n == 2) value = value * 10 + digits[1] - '0';
	return value <= maximum ? value : -1;
}

static int entry_valid(const char *entry, size_t least, size_t most, const char *allowed)
{
	size_t length = strlen(entry);
	return length >= least && length <= most && strspn(entry, allowed) == length;
}

static int parse(struct dial_policy *policy, size_t size)
{
	char *at = policy->text, *end = policy->text + size, *text;
	if (memchr(policy->text, 0, size)) return -1;                     /* a NUL would hide whatever follows it */
	if (!(text = line(&at, end)) || strcmp(text, "flip-dial-policy 1")) return -1;
	int two = (text = line(&at, end)) ? count_line(text, "two", DIAL_POLICY_TWO_MAX) : -1;
	if (two < 0) return -1;
	for (int i = 0; i < two; i++) {
		if (!(text = line(&at, end)) || !entry_valid(text, 1, 2, "0123456789*#+")) return -1;
		policy->two_digit[i] = text;
	}
	int fac = (text = line(&at, end)) ? count_line(text, "fac", DIAL_POLICY_FAC_MAX) : -1;
	if (fac < 0) return -1;
	for (int i = 0; i < fac; i++) {
		if (!(text = line(&at, end)) || !entry_valid(text, 2, 3, "0123456789")) return -1;
		policy->feature_codes[i] = text;
	}
	if (!(text = line(&at, end)) || strcmp(text, "end") || at != end) return -1;
	policy->two_digit[two] = NULL; policy->feature_codes[fac] = NULL;
	return 0;
}

int dial_policy_load(const char *path, struct dial_policy *policy)
{
	if (!policy) return -1;
	memset(policy, 0, sizeof *policy);                                /* both lists empty until the whole file is accepted */
	if (!path) return -1;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0) return -1;
	struct stat st;
	size_t used = 0;
	int valid = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size > 0;
	/* The buffer holds one byte more than a policy may have; a longer file stops there and cannot match its
	 * own size below. */
	while (valid) {
		ssize_t n = read(fd, policy->text + used, sizeof policy->text - used);
		if (n < 0 && errno == EINTR) continue;
		if (n < 0) valid = 0;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(fd);
	if (!valid || used != (size_t)st.st_size || parse(policy, used)) {
		memset(policy, 0, sizeof *policy);
		return -1;
	}
	return 0;
}
