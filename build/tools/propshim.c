// libpropshim.so: LD_PRELOAD for bionic vendor daemons on Debian.
// Answers Android system property reads from text files instead of the
// /dev/__properties__ area (which does not exist outside Android):
//   /run/android-props            runtime values (written by android-shim when a
//                                 daemon calls property_set); last line wins
//   /etc/android-props.defaults   build.prop values from the stock firmware
// Also replaces libhardware_legacy wakelocks (which would block on the Android
// suspend HAL over hwbinder) with the kernel /sys/power/wake_lock interface.
// Overrides: __system_property_get, __system_property_find, __system_property_serial,
// __system_property_area_serial, __system_property_read_callback, __system_property_read, property_get.
// Built freestanding against bionic's libc.so (no NDK): see Makefile target.
#ifdef FLIP_PROPS_HOST_TEST
#include <stddef.h>
#include <stdint.h>
#else
typedef unsigned int size_t;
typedef unsigned int uint32_t;
#endif

extern int open(const char *path, int flags, ...);
extern long read(int fd, void *buf, size_t n);
extern int close(int fd);
extern long write(int fd, const void *buf, size_t n);
extern size_t strlen(const char *s);
extern int strcmp(const char *a, const char *b);
extern int strncmp(const char *a, const char *b, size_t n);
extern int snprintf(char *s, size_t n, const char *format, ...);
extern void *memcpy(void *d, const void *s, size_t n);
extern int memcmp(const void *a, const void *b, size_t n);
extern void *memset(void *d, int c, size_t n);
extern void *malloc(size_t n);
extern void free(void *p);
extern int stat(const char *path, void *record);
extern int sched_yield(void);

#define PROP_NAME_MAX 32
#define PROP_VALUE_MAX 92
#define MAXP 256

struct prop_info {          /* bionic ABI: atomic serial, value[92], then name */
	uint32_t serial;
	char value[PROP_VALUE_MAX];
	char name[128];
};
static struct prop_info cache[MAXP];
static int ncache;
static int cache_busy;
extern int usleep(unsigned int usec);
#ifdef FLIP_PROPS_HOST_TEST
extern int *__errno_location(void);
#define READ_INTERRUPTED (*__errno_location() == 4)
#else
extern int *__errno(void);
#define READ_INTERRUPTED (*__errno() == 4)
#endif
static void cache_lock(void) { while (__sync_lock_test_and_set(&cache_busy, 1)) usleep(1000); }
static void cache_unlock(void) { __sync_lock_release(&cache_busy); }
static void cache_update(struct prop_info *pi, const char *value)
{
	if (!strcmp(pi->value, value)) return;
	uint32_t version = (pi->serial + 2) & 0x00fffffe;
	__atomic_store_n(&pi->serial, pi->serial | 1u, __ATOMIC_RELEASE);
	memcpy(pi->value, value, strlen(value) + 1);
	__atomic_store_n(&pi->serial, ((uint32_t)strlen(value) << 24) | version, __ATOMIC_RELEASE);
}

/* Read the complete file with bounded stack use. Property updates beyond
 * 64KiB must remain visible; a chunk boundary must not split a property. */
static int lookup_file(const char *file, const char *name, char *out)
{
	char buffer[4096], line[512];
	int fd = open(file, 0);
	if (fd < 0) return -1;
	size_t name_length = strlen(name), used = 0;
	int found = -1;
	for (;;) {
		long count = read(fd, buffer, sizeof buffer);
		if (count < 0) { if (READ_INTERRUPTED) continue; break; }
		for (long i = 0; i <= count; i++) {
			if (i == count && count) break;
			if (!count || buffer[i] == '\n') {
				if (used > name_length && line[0] != '#' && name_length < sizeof line &&
				    line[name_length] == '=' && !strncmp(line, name, name_length)) {
					size_t value_length = used - name_length - 1;
					if (value_length >= PROP_VALUE_MAX) value_length = PROP_VALUE_MAX - 1;
					memcpy(out, line + name_length + 1, value_length);
					out[value_length] = 0; found = (int)value_length;
				}
				used = 0;
			} else if (used < sizeof line) line[used++] = buffer[i];
			if (!count) break;
		}
		if (!count) break;
	}
	close(fd);
	return found;
}
#ifdef FLIP_PROPS_HOST_TEST
int flip_props_lookup(const char *file, const char *name, char *out) { return lookup_file(file, name, out); }
#endif

static const char *run_props = "/run/android-props", *default_props = "/etc/android-props.defaults";

/* The two files kept parsed in memory. The stock daemons ask for properties hundreds of times a second (the AT
 * multiplexer polls one in a loop, liblog asks for a tag's level before every record): on Android that is a read of
 * shared memory, and reading both files whole for each question cost about half a core around the clock (measured on
 * the phone: gsm0710muxd 28 % and flip-rild 16 % of a core over eight hours). Now a question costs one
 * stat per file consulted; a file is read again only when its stat record changed. That is enough because every
 * writer either appends (the size grows) or replaces the file by rename (android-shim: another inode); nothing
 * rewrites it in place with the same size. The record is compared whole and never interpreted, so no struct layout
 * is assumed; a change of the access time alone (someone else read the file) only causes one harmless reload. */
struct prop_entry { const char *name, *value; unsigned name_length, value_length; };
struct prop_file {
	char record[256];                   /* the file's stat record when it was read */
	int loaded;                         /* 1: text and slots are this file's content; 0: absent or never read */
	char *text;
	struct prop_entry *slots;           /* open addressing by name; the last line of a name wins */
	unsigned mask;
};
static struct prop_file run_file, default_file;
static int files_busy;
#ifdef FLIP_PROPS_HOST_TEST
static unsigned file_loads;                     /* how often a file was read whole (the tests count it) */
#endif

static unsigned name_hash(const char *name, size_t length)
{
	unsigned h = 2166136261u;
	for (size_t i = 0; i < length; i++) h = (h ^ (unsigned char)name[i]) * 16777619u;
	return h;
}
static void file_forget(struct prop_file *f)
{
	free(f->text); free(f->slots);
	f->text = 0; f->slots = 0; f->mask = 0; f->loaded = 0;
}
/* Read PATH whole and index it by the rules of lookup_file: lines of at most 512 characters, "#" lines skipped,
 * "name=value", an unterminated last line counted, a value cut at PROP_VALUE_MAX - 1. 0 when it could not be
 * read or held: the caller then reads the file directly. */
static int file_load(struct prop_file *f, const char *path)
{
	file_forget(f);
#ifdef FLIP_PROPS_HOST_TEST
	file_loads++;
#endif
	/* O_NOATIME (01000000 on ARM and x86 alike): reading must not move the access time, or each read right after a
	 * change would alter the stat record and ask for another read. Refused when the file is another user's: then
	 * the plain open, and a few extra reads until the access time settles. */
	int fd = open(path, 01000000);
	if (fd < 0) fd = open(path, 0);
	if (fd < 0) return 0;
	size_t capacity = 8192, length = 0;
	char *text = malloc(capacity);
	for (;;) {
		if (!text) { close(fd); return 0; }
		if (length == capacity) {
			char *grown = malloc(capacity * 2);
			if (grown) memcpy(grown, text, length);
			free(text); text = grown; capacity *= 2;
			continue;
		}
		long count = read(fd, text + length, capacity - length);
		if (count < 0) { if (READ_INTERRUPTED) continue; free(text); close(fd); return 0; }
		if (!count) break;
		length += (size_t)count;
	}
	close(fd);
	unsigned lines = 1;
	for (size_t i = 0; i < length; i++) if (text[i] == '\n') lines++;
	unsigned size = 16;
	while (size < lines * 2) size *= 2;
	struct prop_entry *slots = malloc(size * sizeof *slots);
	if (!slots) { free(text); return 0; }
	memset(slots, 0, size * sizeof *slots);
	for (size_t start = 0; start < length;) {
		size_t end = start;
		while (end < length && text[end] != '\n') end++;
		size_t used = end - start;
		if (used > 512) used = 512;                      /* lookup_file keeps the first 512 characters of a line */
		const char *line = text + start;
		size_t equal = 0;
		while (equal < used && line[equal] != '=') equal++;
		if (equal && equal < used && line[0] != '#') {
			size_t value_length = used - equal - 1;
			if (value_length >= PROP_VALUE_MAX) value_length = PROP_VALUE_MAX - 1;
			unsigned at = name_hash(line, equal) & (size - 1);
			while (slots[at].name && (slots[at].name_length != equal || memcmp(slots[at].name, line, equal))) at = (at + 1) & (size - 1);
			slots[at].name = line; slots[at].name_length = (unsigned)equal;
			slots[at].value = line + equal + 1; slots[at].value_length = (unsigned)value_length;
		}
		start = end + 1;
	}
	f->text = text; f->slots = slots; f->mask = size - 1; f->loaded = 1;
	return 1;
}
/* NAME in FILE, as lookup_file answers it: the value's length with the value in OUT, or -1. */
static int cached_lookup(struct prop_file *f, const char *path, const char *name, char *out)
{
	char record[sizeof f->record];
	int spins = 0;
	while (__sync_lock_test_and_set(&files_busy, 1))
		if (++spins > 4000) return lookup_file(path, name, out);   /* never wait for ever (a fork with the lock held) */
		else sched_yield();
	int found = -1, direct = 0;
	memset(record, 0, sizeof record);
	if (stat(path, record)) file_forget(f);                            /* absent: nothing cached, nothing found */
	else {
		if (!f->loaded || memcmp(record, f->record, sizeof record)) {
			if (file_load(f, path)) memcpy(f->record, record, sizeof record);
			else direct = 1;
		}
		if (f->loaded) {
			size_t length = strlen(name);
			unsigned at = name_hash(name, length) & f->mask;
			while (f->slots[at].name && (f->slots[at].name_length != length || memcmp(f->slots[at].name, name, length))) at = (at + 1) & f->mask;
			if (f->slots[at].name) {
				found = (int)f->slots[at].value_length;
				memcpy(out, f->slots[at].value, f->slots[at].value_length);
				out[found] = 0;
			}
		}
	}
	__sync_lock_release(&files_busy);
	return direct ? lookup_file(path, name, out) : found;
}
static int lookup_run(const char *name, char *out) { return cached_lookup(&run_file, run_props, name, out); }
static int lookup_default(const char *name, char *out) { return cached_lookup(&default_file, default_props, name, out); }
#ifdef FLIP_PROPS_HOST_TEST
void flip_props_paths(const char *run, const char *defaults)
{
	while (__sync_lock_test_and_set(&files_busy, 1)) sched_yield();
	file_forget(&run_file); file_forget(&default_file);
	run_props = run; default_props = defaults;
	__sync_lock_release(&files_busy);
}
int flip_props_cached(const char *name, char *out) { return lookup_run(name, out); }
unsigned flip_props_loads(void) { return file_loads; }
#endif

/* liblog asks for log.tag.<TAG>, persist.log.tag.<TAG>, then log.tag and persist.log.tag before it formats a record
 * and sends it to the collector (android-shim), which keeps only records at flip.debug.log_level (default 5, W) and
 * above. A lower answer is raised to that level, so a record the collector would drop is never formatted, sent or
 * woken for: the stock RIL and IMS stack log every AT line and state change at I or D. The global keys
 * always answer; a tag without a key of its own stays absent (and takes no cache slot), and liblog uses them. */
static int log_level(char c)
{
	switch (c) {
	case 'V': case 'v': return 2;
	case 'D': case 'd': return 3;
	case 'I': case 'i': return 4;
	case 'W': case 'w': return 5;
	case 'E': case 'e': return 6;
	case 'F': case 'f': case 'A': case 'a': return 7;   /* "false" is liblog's silent */
	case 'S': case 's': return 8;
	}
	return -1;
}
static int log_floor(const char *name, char *value, int r)
{
	int global = !strcmp(name, "log.tag") || !strcmp(name, "persist.log.tag");
	if (!global && (r <= 0 || (strncmp(name, "log.tag.", 8) && strncmp(name, "persist.log.tag.", 16)))) return r;
	char text[PROP_VALUE_MAX];
	int floor = 5;
	if (lookup_run("flip.debug.log_level", text) == 1 && text[0] >= '2' && text[0] <= '7') floor = text[0] - '0';
	if (r > 0 && log_level(value[0]) >= floor) return r;
	value[0] = "??VDIWEF"[floor]; value[1] = 0;
	return 1;
}

static int get(const char *name, char *value)
{
	int r = lookup_run(name, value);
	if (r < 0) r = lookup_default(name, value);
	/* Android init synthesizes these aliases from the per-partition values.
	 * They are used in modem capability and device identity RPCs. */
	if (r < 0 && !strncmp(name, "ro.product.", 11)) {
		const char *suffix = name + 11;
		if (!strcmp(suffix, "model") || !strcmp(suffix, "manufacturer") ||
		    !strcmp(suffix, "brand") || !strcmp(suffix, "device") || !strcmp(suffix, "name")) {
			const char *sources[] = { "product", "odm", "vendor", "system_ext", "system" };
			for (int i = 0; i < 5 && r < 0; i++) {
				char key[96]; snprintf(key, sizeof key, "ro.product.%s.%s", sources[i], suffix);
				r = lookup_default(key, value);
			}
		}
	}
	r = log_floor(name, value, r);
	if (r < 0) { value[0] = 0; return 0; }
	return r;
}

int __system_property_get(const char *name, char *value)
{
	return get(name, value);
}

int property_get(const char *key, char *value, const char *default_value)
{
	int r = get(key, value);
	if (r == 0 && default_value) {
		size_t l = strlen(default_value);
		if (l >= PROP_VALUE_MAX) l = PROP_VALUE_MAX - 1;
		memcpy(value, default_value, l);
		value[l] = 0;
		r = (int)l;
	}
	return r;
}

static int log_globals_seen;
/* liblog reads its global level keys only when it needs them (a tag without a key of its own) and only if this serial
 * changed since its previous record; on Android every property set changes it. Without a property area bionic
 * answers a constant, so a process whose first record used a keyed tag never loaded the global keys and sent every
 * other tag's records at every level. Changing on each call until liblog has looked them up makes the first record
 * of such a tag load them; after that the cached keys follow value changes through __system_property_serial. */
uint32_t __system_property_area_serial(void)
{
	static uint32_t calls;
	return __atomic_load_n(&log_globals_seen, __ATOMIC_RELAXED) ? 0 : __atomic_add_fetch(&calls, 1, __ATOMIC_RELAXED);
}

const struct prop_info *__system_property_find(const char *name)
{
	char v[PROP_VALUE_MAX];
	if (!strcmp(name, "log.tag") || !strcmp(name, "persist.log.tag")) __atomic_store_n(&log_globals_seen, 1, __ATOMIC_RELAXED);
	if (!get(name, v) && lookup_run(name, v) < 0 && lookup_default(name, v) < 0)
		return 0;                               /* property does not exist */
	cache_lock();
	for (int i = 0; i < ncache; i++)
		if (!strcmp(cache[i].name, name)) { cache_update(&cache[i], v); cache_unlock(); return &cache[i]; }
	if (ncache >= MAXP) { cache_unlock(); return 0; }
	struct prop_info *pi = &cache[ncache++];
	size_t l = strlen(name);
	if (l >= sizeof pi->name) l = sizeof pi->name - 1;
	memcpy(pi->name, name, l); pi->name[l] = 0;
	cache_update(pi, v);
	cache_unlock();
	return pi;
}

uint32_t __system_property_serial(const struct prop_info *pi)
{
	char v[PROP_VALUE_MAX]; get(pi->name, v);
	cache_lock(); cache_update((struct prop_info *)pi, v);
	uint32_t serial = pi->serial; cache_unlock(); return serial;
}

void __system_property_read_callback(const struct prop_info *pi,
	void (*cb)(void *cookie, const char *name, const char *value, uint32_t serial), void *cookie)
{
	char v[PROP_VALUE_MAX];
	get(pi->name, v);
	cb(cookie, pi->name, v, __system_property_serial(pi));
}

int __system_property_read(const struct prop_info *pi, char *name, char *value)
{
	if (name) { size_t l = strlen(pi->name); memcpy(name, pi->name, l + 1); }
	return get(pi->name, value);
}

/* ---- libhardware_legacy wakelocks -> kernel wakelock sysfs ---- */
static int write_str(const char *path, const char *s)
{
	int fd = open(path, 1 /* O_WRONLY */);
	if (fd < 0) return -1;
	long r = write(fd, s, strlen(s));
	close(fd);
	return r < 0 ? -1 : 0;
}

int acquire_wake_lock(int lock, const char *id)
{
	(void)lock;
	write_str("/sys/power/wake_lock", id);
	return 0;
}

int release_wake_lock(const char *id)
{
	write_str("/sys/power/wake_unlock", id);
	return 0;
}
