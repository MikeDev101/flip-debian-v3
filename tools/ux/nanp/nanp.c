#define _POSIX_C_SOURCE 200809L
#include "nanp.h"

#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

struct nanp_db {
	const uint8_t *map;
	size_t size;
	uint32_t n, nstr;
	const uint8_t *entries;  /* n × 6 bytes */
	const uint8_t *offsets;  /* nstr × 4 bytes */
	const char *strings;
	size_t strings_len;
};

static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }

nanp_db *nanp_open(const char *path)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) return NULL;
	struct stat st;
	nanp_db *db = NULL;
	if (!fstat(fd, &st) && st.st_size >= 16) {
		void *m = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
		if (m != MAP_FAILED) {
			const uint8_t *p = m;
			uint32_t n = rd32(p + 8), ns = rd32(p + 12);
			size_t need = 16 + (size_t)n * 6 + (size_t)ns * 4;
			if (!memcmp(p, "NANP1\0\0\0", 8) && n < 1000000 && ns < 1000000 && need <= (size_t)st.st_size &&
			    (db = calloc(1, sizeof *db))) {
				db->map = p, db->size = (size_t)st.st_size, db->n = n, db->nstr = ns;
				db->entries = p + 16, db->offsets = p + 16 + (size_t)n * 6;
				db->strings = (const char *)p + need, db->strings_len = (size_t)st.st_size - need;
			} else munmap(m, (size_t)st.st_size);
		}
	}
	close(fd);
	return db;
}

void nanp_close(nanp_db *db)
{
	if (!db) return;
	munmap((void *)db->map, db->size);
	free(db);
}

static const char *find(const nanp_db *db, uint32_t key)
{
	uint32_t lo = 0, hi = db->n;
	while (lo < hi) {
		uint32_t mid = lo + (hi - lo) / 2, k = rd32(db->entries + (size_t)mid * 6);
		if (k == key) {
			const uint8_t *e = db->entries + (size_t)mid * 6;
			uint32_t idx = (uint32_t)e[4] | (uint32_t)e[5] << 8;
			if (idx >= db->nstr) return NULL;
			uint32_t off = rd32(db->offsets + (size_t)idx * 4);
			if (off >= db->strings_len || !memchr(db->strings + off, 0, db->strings_len - off)) return NULL;
			return db->strings + off;
		}
		if (k < key) lo = mid + 1;
		else hi = mid;
	}
	return NULL;
}

const char *nanp_lookup(const nanp_db *db, const char *number)
{
	char d[16];
	size_t n = 0;
	int plus = 0;
	if (!db || !number) return NULL;
	for (const char *p = number; *p; p++) {
		if (*p == ',' || *p == ';') break; /* pause/wait suffix */
		if (*p == '+' && n == 0) plus = 1;
		else if (*p >= '0' && *p <= '9') { if (n >= sizeof d - 1) return NULL; d[n++] = *p; }
	}
	d[n] = 0;
	const char *s = d;
	if (n == 11 && d[0] == '1') s = d + 1;          /* 1NPANXXXXXX or +1… */
	else if (n != 10 || plus) return NULL;            /* national 10-digit only; other countries: NULL */
	if (s[0] < '2' || s[3] < '2') return NULL;        /* NANP: NPA and NXX start 2-9 */
	for (int len = 7; len >= 4; len--) {               /* "1" + NPA + up to 3 digits of NXX */
		uint32_t v = 1;
		for (int i = 0; i < len - 1; i++) v = v * 10 + (uint32_t)(s[i] - '0');
		const char *r = find(db, (uint32_t)len << 28 | v);
		if (r) return r;
	}
	return NULL;
}
