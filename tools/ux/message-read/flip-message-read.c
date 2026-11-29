/* flip-message-read: the Messages list and a conversation, read in C (the interface's two reads, run on every open).
 *
 *   flip-message-read threads-ui [OFFSET]
 *   flip-message-read thread-ui THREAD [BEFORE] [--parts]
 *
 * Prints exactly what flip-message (Python) prints for the same command: test_message_read.py compares the two on
 * the same stores. flip-message stays the one writer: every command of it first takes in the spool, removes recorded
 * attachments, settles abandoned sends and brings the conversation index up to date. This program reads only when
 * none of that has anything to do, and otherwise runs flip-message with the same arguments (exec), so the answer is
 * always flip-message's. "Nothing to do" is checked, not assumed:
 *   - the spool (STORE/messages) holds no entry this user can read (the radio's spool is not the interface's: an
 *     unreadable one is what flip-message itself sees);
 *   - no recorded attachment removal is pending, and no outgoing message is "Sending";
 *   - every message is indexed for its present peers and MMS addresses, has a read state, and no index row is left
 *     for a deleted message;
 *   - the index was made from the inputs it depends on as they are now (own numbers, region): conversations.sync
 *     records them raw (message_sync_inputs: own-number files, carrier, region tables), compared raw here;
 *   - the store opens read-only and has every table and column read below (any SQLite error hands over).
 * Opening a conversation went from 700 ms (Python's start and imports) to a few milliseconds (2026-11-28). */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <regex.h>
#include <sqlite3.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define PYTHON_CLI "/usr/local/sbin/flip-message"

static char **saved_argv;
static sqlite3 *db;

/* Hand the command to flip-message: it does whatever is pending, then answers. */
static void hand_over(void)
{
	const char *cli = getenv("FLIP_MESSAGE_PYTHON");
	if (!cli || !*cli) cli = PYTHON_CLI;
	if (db) { sqlite3_close(db); db = NULL; }
	fflush(stdout);
	saved_argv[0] = (char *)"flip-message";
	execv(cli, saved_argv);
	fprintf(stderr, "flip-message-read: cannot run %s: %s\n", cli, strerror(errno));
	_exit(127);
}

/* ---------------------------------------------------------------------------------------------- small text tools */
struct buf { char *s; size_t n, cap; };

static void put(struct buf *b, const char *s, size_t n)
{
	if (b->n + n + 1 > b->cap) {
		size_t cap = b->cap ? b->cap : 64;
		while (cap < b->n + n + 1) cap *= 2;
		char *grown = realloc(b->s, cap);
		if (!grown) { perror("flip-message-read"); exit(1); }
		b->s = grown; b->cap = cap;
	}
	memcpy(b->s + b->n, s, n); b->n += n; b->s[b->n] = 0;
}
static void puts_(struct buf *b, const char *s) { put(b, s, strlen(s)); }

/* One UTF-8 character at S (at most N bytes): its length (1 for a stray byte) and code point. */
static size_t utf8_next(const unsigned char *s, size_t n, unsigned *cp)
{
	unsigned c = s[0];
	size_t len = c < 0x80 ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : (c >> 3) == 30 ? 4 : 1;
	if (len > n) len = 1;
	for (size_t i = 1; i < len; i++) if ((s[i] & 0xC0) != 0x80) { len = 1; break; }
	if (len == 1) { *cp = c; return 1; }
	unsigned v = c & (0x7F >> len);
	for (size_t i = 1; i < len; i++) v = (v << 6) | (s[i] & 0x3F);
	*cp = v; return len;
}

/* Python's str.isspace() for str.split(): the code points it splits on. */
static bool py_space(unsigned cp)
{
	return (cp >= 0x09 && cp <= 0x0D) || (cp >= 0x1C && cp <= 0x20) || cp == 0x85 || cp == 0xA0 || cp == 0x1680 ||
	       (cp >= 0x2000 && cp <= 0x200A) || cp == 0x2028 || cp == 0x2029 || cp == 0x202F || cp == 0x205F || cp == 0x3000;
}

/* The first MAX characters (code points) of S, as Python's s[:MAX]. */
static void first_chars(struct buf *out, const char *s, size_t n, size_t max)
{
	size_t i = 0, count = 0; unsigned cp;
	while (i < n && count < max) { i += utf8_next((const unsigned char *)s + i, n - i, &cp); count++; }
	put(out, s, i);
}

/* " ".join(s.split()): runs of whitespace become one space, none at either end. */
static void collapse(struct buf *out, const char *s, size_t n)
{
	size_t i = 0; bool pending = false; unsigned cp;
	while (i < n) {
		size_t len = utf8_next((const unsigned char *)s + i, n - i, &cp);
		if (py_space(cp)) pending = out->n > 0;
		else { if (pending) put(out, " ", 1); pending = false; put(out, s + i, len); }
		i += len;
	}
}

/* flip-message's escaped(): backslash, tab, CR and LF written as \\ \t \r \n, NUL as U+FFFD. */
static void field(const char *s, size_t n, bool last)
{
	for (size_t i = 0; i < n; i++) {
		switch (s[i]) {
		case '\\': fputs("\\\\", stdout); break;
		case '\t': fputs("\\t", stdout); break;
		case '\r': fputs("\\r", stdout); break;
		case '\n': fputs("\\n", stdout); break;
		case '\0': fputs("\xEF\xBF\xBD", stdout); break;
		default: putchar(s[i]);
		}
	}
	putchar(last ? '\n' : '\t');
}

/* --------------------------------------------------------------------------------------------- list_time.timestamp */
static bool use24(void)
{
	char text[16] = ""; FILE *f = fopen("/etc/flip/time_format", "r");
	if (!f) return false;
	size_t n = fread(text, 1, sizeof text - 1, f); fclose(f); text[n] = 0;
	char *s = text; while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++;
	size_t m = strlen(s); while (m && strchr(" \t\r\n", s[m - 1])) s[--m] = 0;
	return !strcmp(s, "24");
}

static void timestamp(char *out, size_t size, double created, bool compact, bool date_for_older)
{
	time_t when = (time_t)floor(created), now = time(NULL);
	struct tm local, today; localtime_r(&when, &local); localtime_r(&now, &today);
	bool h24 = use24();
	if (compact || date_for_older) {
		if (local.tm_year == today.tm_year && local.tm_yday == today.tm_yday) {
			if (h24) { strftime(out, size, "%H:%M", &local); return; }
			char t[32]; strftime(t, sizeof t, "%I:%M %p", &local);
			const char *s = t; while (*s == '0') s++;                 /* .lstrip("0") */
			snprintf(out, size, "%s", s); return;
		}
		if (date_for_older) {
			if (local.tm_year == today.tm_year) { char b[8]; strftime(b, sizeof b, "%b", &local); snprintf(out, size, "%s %d", b, local.tm_mday); }
			else strftime(out, size, "%m/%d/%y", &local);
			return;
		}
	}
	strftime(out, size, h24 ? "%b %d, %H:%M" : "%b %d, %I:%M %p", &local);
}

/* --------------------------------------------------------------------------------------------- store and checks */
static const char *store_root(void)
{
	const char *root = getenv("FLIP_SMS_STORE");
	return root && *root ? root : "/var/lib/flip";
}

static char *path_in(const char *root, const char *name)
{
	char *path; if (asprintf(&path, "%s/%s", root, name) < 0) exit(1);
	return path;
}

/* SQLite's text of column I as a pointer and length (a NULL is ""). */
static const char *col(sqlite3_stmt *st, int i, size_t *n)
{
	const char *s = (const char *)sqlite3_column_text(st, i);
	*n = s ? (size_t)sqlite3_column_bytes(st, i) : 0;
	return s ? s : "";
}

static sqlite3_stmt *prepare(const char *sql)
{
	sqlite3_stmt *st;
	if (sqlite3_prepare_v2(db, sql, -1, &st, NULL) != SQLITE_OK) hand_over();
	return st;
}

static long long count_of(const char *sql)
{
	sqlite3_stmt *st = prepare(sql);
	long long n = -1;
	int rc = sqlite3_step(st);
	if (rc == SQLITE_ROW) n = sqlite3_column_int64(st, 0);
	sqlite3_finalize(st);
	if (rc != SQLITE_ROW) hand_over();
	return n;
}

static bool table(const char *name)
{
	sqlite3_stmt *st = prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?");
	sqlite3_bind_text(st, 1, name, -1, SQLITE_STATIC);
	int rc = sqlite3_step(st); sqlite3_finalize(st);
	if (rc != SQLITE_ROW && rc != SQLITE_DONE) hand_over();
	return rc == SQLITE_ROW;
}

static bool column_exists(const char *tablename, const char *column)
{
	char *sql; if (asprintf(&sql, "SELECT 1 FROM pragma_table_info('%s') WHERE name=?", tablename) < 0) exit(1);
	sqlite3_stmt *st = prepare(sql); free(sql);
	sqlite3_bind_text(st, 1, column, -1, SQLITE_STATIC);
	int rc = sqlite3_step(st); sqlite3_finalize(st);
	return rc == SQLITE_ROW;
}

/* The spool holds an entry this user can read (flip-message would take it in): message_store.SPOOL_ENTRY. */
static bool spool_pending(const char *root)
{
	char *path = path_in(root, "messages");
	int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	free(path);
	if (fd < 0) return errno != ENOENT && errno != EACCES && errno != EPERM ? true : false;   /* a link etc.: hand over */
	DIR *dir = fdopendir(fd);
	if (!dir) { close(fd); return true; }
	regex_t entry;
	regcomp(&entry, "^[0-9A-Za-z][0-9A-Za-z_-]{0,63}(\\.r[0-9a-f]{16})?\\.pdu$", REG_EXTENDED | REG_NOSUB);
	bool found = false;
	for (struct dirent *e; !found && (e = readdir(dir));) found = !regexec(&entry, e->d_name, 0, NULL, 0);
	regfree(&entry); closedir(dir);
	return found;
}

/* The raw inputs of the index, as conversations.sync_inputs writes them: each file or variable present ("+" and its
 * bytes) or absent ("-"), then the own addresses the store keeps, joined by RS (0x1E). */
static void input_part(struct buf *b, const char *bytes, size_t n, bool present)
{
	if (b->n) put(b, "\x1e", 1);
	if (!present) { put(b, "-", 1); return; }
	put(b, "+", 1); put(b, bytes, n);
}
static void input_file(struct buf *b, const char *path)
{
	FILE *f = fopen(path, "rb");
	if (!f) { input_part(b, NULL, 0, false); return; }
	struct buf content = {0}; char chunk[4096]; size_t n;
	while ((n = fread(chunk, 1, sizeof chunk, f)) > 0) put(&content, chunk, n);
	fclose(f);
	input_part(b, content.s ? content.s : "", content.n, true);
	free(content.s);
}
static void input_env(struct buf *b, const char *name)
{
	const char *v = getenv(name);
	input_part(b, v ? v : "", v ? strlen(v) : 0, v != NULL);
}

static bool index_current(const char *root)
{
	if (!table("message_conversations") || !table("message_read_state") || !table("message_own_addresses") ||
	    !table("message_sync_inputs"))
		return false;
	/* conversations.sync's own selection, but for the own numbers and region, which are the recorded inputs */
	bool mms = table("mms");
	const char *stale = mms ?
		"SELECT count(*) FROM messages a LEFT JOIN mms m ON m.message=a.id LEFT JOIN message_conversations c ON "
		"c.message=a.id WHERE a.kind NOT IN ('service','wap') AND (c.message IS NULL OR c.source_peer!=a.peer OR "
		"c.source_updated!=coalesce(m.updated,0))" :
		"SELECT count(*) FROM messages a LEFT JOIN message_conversations c ON c.message=a.id WHERE a.kind NOT IN "
		"('service','wap') AND (c.message IS NULL OR c.source_peer!=a.peer OR c.source_updated!=0)";
	if (count_of(stale)) return false;
	if (count_of("SELECT count(*) FROM messages WHERE id NOT IN (SELECT message FROM message_read_state)")) return false;
	if (count_of("SELECT count(*) FROM message_conversations WHERE message NOT IN (SELECT id FROM messages)")) return false;
	struct buf now = {0};
	puts_(&now, "v1");
	input_env(&now, "FLIP_LINE1");
	input_file(&now, "/etc/flip/line1");
	char *line1 = path_in(root, "line1"); input_file(&now, line1); free(line1);
	input_env(&now, "FLIP_REGION");
	const char *carrier = getenv("FLIP_CARRIER_JSON");
	input_file(&now, carrier && *carrier ? carrier : "/etc/flip/carrier.json");
	const char *regions = getenv("FLIP_PHONE_REGIONS");
	input_file(&now, regions && *regions ? regions : "/usr/share/flip/phone-regions.json");
	sqlite3_stmt *st = prepare("SELECT address FROM message_own_addresses ORDER BY address");
	while (sqlite3_step(st) == SQLITE_ROW) { size_t n; const char *s = col(st, 0, &n); input_part(&now, s, n, true); }
	sqlite3_finalize(st);
	st = prepare("SELECT inputs FROM message_sync_inputs");
	bool same = false;
	if (sqlite3_step(st) == SQLITE_ROW) { size_t n; const char *s = col(st, 0, &n); same = n == now.n && !memcmp(s, now.s, n); }
	sqlite3_finalize(st); free(now.s);
	return same;
}

static void open_and_check(void)
{
	const char *root = store_root();
	char *path = path_in(root, "messages.sqlite");
	struct stat info;
	bool usable = !stat(path, &info) && S_ISREG(info.st_mode) &&
		sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW, NULL) == SQLITE_OK;
	free(path);
	if (!usable) hand_over();
	sqlite3_busy_timeout(db, 5000);
	/* one read transaction for the checks and the answer: nothing changes between them */
	if (sqlite3_exec(db, "BEGIN", NULL, NULL, NULL) != SQLITE_OK) hand_over();
	if (spool_pending(root)) hand_over();
	if (table("message_file_cleanup") && count_of("SELECT count(*) FROM message_file_cleanup")) hand_over();
	if (count_of("SELECT count(*) FROM messages WHERE direction='outgoing' AND status LIKE 'Sending%'")) hand_over();
	if (!index_current(root)) hand_over();
}

/* --------------------------------------------------------------------------------------------------- threads-ui */
static void preview(struct buf *out, const char *body, size_t n, const char *kind)
{
	struct buf text = {0};
	collapse(&text, body, n);
	if (!strcmp(kind, "mms") && (!text.n || !strcmp(text.s, "[MMS]"))) { puts_(out, "Picture message"); free(text.s); return; }
	first_chars(out, text.s ? text.s : "", text.n, 90);
	free(text.s);
}

/* ", ".join(json.loads(participants)): a JSON array of strings. Anything else hands over. */
static void participants(struct buf *out, const char *s, size_t n)
{
	size_t i = 0; bool first = true;
	while (i < n && s[i] == ' ') i++;
	if (i >= n || s[i++] != '[') hand_over();
	for (;;) {
		while (i < n && strchr(" \t\r\n,", s[i])) i++;
		if (i < n && s[i] == ']') return;
		if (i >= n || s[i++] != '"') hand_over();
		if (!first) put(out, ", ", 2);
		first = false;
		while (i < n && s[i] != '"') {
			if (s[i] != '\\') { put(out, s + i, 1); i++; continue; }
			if (++i >= n) hand_over();
			char e = s[i++];
			const char *simple = strchr("\"\\/bfnrt", e) ? "\"\\/\b\f\n\r\t" + (strchr("\"\\/bfnrt", e) - "\"\\/bfnrt") : NULL;
			if (simple) { put(out, simple, 1); continue; }
			if (e != 'u' || i + 4 > n) hand_over();
			unsigned cp = 0;
			for (int k = 0; k < 4; k++) {
				char h = s[i++]; cp <<= 4;
				cp |= h >= '0' && h <= '9' ? (unsigned)(h - '0') : h >= 'a' && h <= 'f' ? (unsigned)(h - 'a' + 10) :
				      h >= 'A' && h <= 'F' ? (unsigned)(h - 'A' + 10) : (hand_over(), 0u);
			}
			if (cp >= 0xD800 && cp <= 0xDBFF) {                      /* a surrogate pair */
				if (i + 6 > n || s[i] != '\\' || s[i + 1] != 'u') hand_over();
				unsigned lo = 0; i += 2;
				for (int k = 0; k < 4; k++) { char h = s[i++]; lo <<= 4; lo |= h >= '0' && h <= '9' ? (unsigned)(h - '0') :
					h >= 'a' && h <= 'f' ? (unsigned)(h - 'a' + 10) : h >= 'A' && h <= 'F' ? (unsigned)(h - 'A' + 10) : (hand_over(), 0u); }
				if (lo < 0xDC00 || lo > 0xDFFF) hand_over();
				cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
			} else if (cp >= 0xDC00 && cp <= 0xDFFF) hand_over();
			char u[4]; size_t len;
			if (cp < 0x80) { u[0] = (char)cp; len = 1; }
			else if (cp < 0x800) { u[0] = (char)(0xC0 | cp >> 6); u[1] = (char)(0x80 | (cp & 0x3F)); len = 2; }
			else if (cp < 0x10000) { u[0] = (char)(0xE0 | cp >> 12); u[1] = (char)(0x80 | (cp >> 6 & 0x3F)); u[2] = (char)(0x80 | (cp & 0x3F)); len = 3; }
			else { u[0] = (char)(0xF0 | cp >> 18); u[1] = (char)(0x80 | (cp >> 12 & 0x3F)); u[2] = (char)(0x80 | (cp >> 6 & 0x3F)); u[3] = (char)(0x80 | (cp & 0x3F)); len = 4; }
			put(out, u, len);
		}
		if (i >= n) hand_over();
		i++;                                                           /* the closing quote */
	}
}

#define DRAFT_THREAD "length(%1$s) >= 64 AND substr(%1$s,1,64) NOT GLOB '*[^0-9a-f]*' AND (length(%1$s)=64 OR substr(%1$s,65,1)='~')"

static void threads_ui(long long offset)
{
	bool drafts = table("message_drafts");
	if (!offset && drafts) {                                           /* conversations.unsent */
		char *sql; if (asprintf(&sql, "SELECT substr(d.key,1,64) AS thread,d.recipient,d.body FROM message_drafts d WHERE "
			DRAFT_THREAD " AND NOT EXISTS (SELECT 1 FROM message_conversations c WHERE c.thread=substr(d.key,1,64)) "
			"ORDER BY d.updated DESC", "d.key") < 0) exit(1);
		sqlite3_stmt *st = prepare(sql); free(sql);
		struct buf seen = {0};
		while (sqlite3_step(st) == SQLITE_ROW) {
			size_t tn, rn, bn; const char *thread = col(st, 0, &tn), *recipient = col(st, 1, &rn), *body = col(st, 2, &bn);
			char key[70]; snprintf(key, sizeof key, "|%.*s|", (int)tn, thread);
			if (seen.s && strstr(seen.s, key)) continue;
			puts_(&seen, key);
			struct buf flat = {0}, cut = {0};
			for (size_t i = 0; i < bn; i++) put(&flat, body[i] == '\n' ? " " : body + i, 1);
			first_chars(&cut, flat.s ? flat.s : "", flat.n, 90);
			field(thread, tn, false); field("-", 1, false); field("Draft", 5, false); field("Draft", 5, false);
			field(recipient, rn, false); field(cut.s ? cut.s : "", cut.n, true);
			free(flat.s); free(cut.s);
		}
		sqlite3_finalize(st); free(seen.s);
	}
	struct buf drafted = {0};
	if (drafts) {                                                      /* conversations.drafted */
		char *sql; if (asprintf(&sql, "SELECT DISTINCT substr(key,1,64) FROM message_drafts WHERE " DRAFT_THREAD
			" AND (coalesce(body,'') <> '' OR coalesce(paths,'[]') NOT IN ('', '[]'))", "key") < 0) exit(1);
		sqlite3_stmt *st = prepare(sql); free(sql);
		while (sqlite3_step(st) == SQLITE_ROW) { size_t n; const char *s = col(st, 0, &n); put(&drafted, "|", 1); put(&drafted, s, n); put(&drafted, "|", 1); }
		sqlite3_finalize(st);
	}
	sqlite3_stmt *st = prepare(
		"WITH ranked AS (SELECT a.id,a.created,c.thread,c.participants,"
		"row_number() OVER (PARTITION BY c.thread ORDER BY a.created DESC,a.id DESC) AS rank,"
		"first_value(a.id) OVER (PARTITION BY c.thread ORDER BY a.rowid DESC) AS arrived,"
		"count(*) OVER (PARTITION BY c.thread) AS count,"
		"sum(coalesce(r.seen,0)=0) OVER (PARTITION BY c.thread) AS unread "
		"FROM messages a JOIN message_conversations c ON c.message=a.id LEFT JOIN message_read_state r ON r.message=a.id "
		"WHERE a.kind NOT IN ('service','wap')) "
		"SELECT a.id,a.direction,a.peer,a.created,substr(a.body,1,120) AS body,a.status,a.kind,n.thread,n.participants,"
		"n.count,n.unread,n.arrived FROM ranked n JOIN messages a ON a.id=n.id WHERE rank=1 "
		"ORDER BY a.created DESC,a.id DESC LIMIT 50 OFFSET ?");
	sqlite3_bind_int64(st, 1, offset);
	int rc;
	while ((rc = sqlite3_step(st)) == SQLITE_ROW) {
		size_t dn, bn, sn, kn, tn, pn, an;
		const char *direction = col(st, 1, &dn), *body = col(st, 4, &bn), *status = col(st, 5, &sn), *kind = col(st, 6, &kn);
		const char *thread = col(st, 7, &tn), *people = col(st, 8, &pn), *arrived = col(st, 11, &an);
		bool unread = sqlite3_column_int64(st, 10) != 0;
		char key[70]; snprintf(key, sizeof key, "|%.*s|", (int)tn, thread);
		bool draft = drafted.s && strstr(drafted.s, key);
		const char *state = draft ? (unread ? "Unread Draft" : "Draft") : unread ? "Unread" : NULL;
		char when[64]; timestamp(when, sizeof when, sqlite3_column_double(st, 3), false, true);
		struct buf names = {0}, text = {0};
		participants(&names, people, pn);
		if (!strcmp(direction, "outgoing")) puts_(&text, "You: ");
		preview(&text, body, bn, kind);
		field(thread, tn, false); field(arrived, an, false);
		if (state) field(state, strlen(state), false); else field(status, sn, false);
		field(when, strlen(when), false);
		field(names.s ? names.s : "", names.n, false);
		field(text.s ? text.s : "", text.n, true);
		free(names.s); free(text.s);
	}
	if (rc != SQLITE_DONE) hand_over();
	sqlite3_finalize(st); free(drafted.s);
}

/* ---------------------------------------------------------------------------------------------------- thread-ui */
struct part { char *type, *name, *path; };

/* flip-message attachment_parts: the parts the bubble lists, in order (no SMIL; text only as an attachment). */
static size_t attachment_parts(const char *id, bool outgoing, struct part **out)
{
	*out = NULL;
	if (!table("mms_parts")) return 0;
	bool roles = table("mms_part_roles"), names = column_exists("mms_parts", "name"), paths = column_exists("mms_parts", "path");
	char *sql;
	if (asprintf(&sql, "SELECT p.content_type,%s,%s,%s FROM mms_parts p WHERE p.message=? ORDER BY p.sequence",
	             names ? "p.name" : "NULL", paths ? "p.path" : "NULL",
	             roles ? "(SELECT r.role FROM mms_part_roles r WHERE r.message=p.message AND r.sequence=p.sequence)" : "NULL") < 0) exit(1);
	sqlite3_stmt *st; int rc = sqlite3_prepare_v2(db, sql, -1, &st, NULL); free(sql);
	if (rc != SQLITE_OK) return 0;                                     /* flip-message: an OperationalError, no parts */
	sqlite3_bind_text(st, 1, id, -1, SQLITE_STATIC);
	size_t count = 0;
	while (sqlite3_step(st) == SQLITE_ROW) {
		size_t tn, nn, pn; const char *type = col(st, 0, &tn), *name = col(st, 1, &nn), *path = col(st, 2, &pn);
		const char *role = (const char *)sqlite3_column_text(st, 3);
		if (!strcmp(type, "application/smil")) continue;
		if (!strcmp(type, "text/plain") && !outgoing && !(role && !strcmp(role, "attachment"))) continue;
		struct part *grown = realloc(*out, (count + 1) * sizeof **out);
		if (!grown) exit(1);
		*out = grown;
		(*out)[count].type = strndup(type, tn); (*out)[count].name = strndup(name, nn); (*out)[count].path = strndup(path, pn);
		count++;
	}
	sqlite3_finalize(st);
	return count;
}

static void thread_ui(const char *thread, const char *before, bool with_parts)
{
	double created = 0; char *before_id = NULL;
	if (before) {
		sqlite3_stmt *st = prepare("SELECT created,id FROM messages WHERE id=?");
		sqlite3_bind_text(st, 1, before, -1, SQLITE_STATIC);
		if (sqlite3_step(st) != SQLITE_ROW) { sqlite3_finalize(st); hand_over(); }   /* flip-message says why */
		created = sqlite3_column_double(st, 0); before_id = strdup((const char *)sqlite3_column_text(st, 1));
		sqlite3_finalize(st);
	}
	sqlite3_stmt *st = prepare(before ?
		"SELECT * FROM (SELECT a.id,a.direction,a.peer,a.created,a.body,a.status,a.kind,a.rowid AS r FROM messages a "
		"JOIN message_conversations c ON c.message=a.id WHERE c.thread=? AND (a.created,a.id)<(?,?) "
		"ORDER BY a.created DESC,a.id DESC LIMIT 50) ORDER BY created,id" :
		"SELECT * FROM (SELECT a.id,a.direction,a.peer,a.created,a.body,a.status,a.kind,a.rowid AS r FROM messages a "
		"JOIN message_conversations c ON c.message=a.id WHERE c.thread=? "
		"ORDER BY a.created DESC,a.id DESC LIMIT 50) ORDER BY created,id");
	sqlite3_bind_text(st, 1, thread, -1, SQLITE_STATIC);
	if (before) { sqlite3_bind_double(st, 2, created); sqlite3_bind_text(st, 3, before_id, -1, SQLITE_STATIC); }
	int rc;
	while ((rc = sqlite3_step(st)) == SQLITE_ROW) {
		size_t idn, dn, pn, bn, sn, kn;
		const char *id = col(st, 0, &idn), *direction = col(st, 1, &dn), *peer = col(st, 2, &pn);
		const char *body = col(st, 4, &bn), *status = col(st, 5, &sn), *kind = col(st, 6, &kn);
		char *ident = strndup(id, idn);
		struct part *parts = NULL;
		size_t count = with_parts ? attachment_parts(ident, !strcmp(direction, "outgoing"), &parts) : 0;
		bool stand_in = false;                                         /* flip-message stand_in */
		if (!strcmp(kind, "mms") && count) {
			char label[48]; snprintf(label, sizeof label, "[%zu attachment%s]", count, count == 1 ? "" : "s");
			stand_in = (bn == 5 && !memcmp(body, "[MMS]", 5)) || (bn == strlen(label) && !memcmp(body, label, bn));
		}
		char when[64]; timestamp(when, sizeof when, sqlite3_column_double(st, 3), true, false);
		field(id, idn, false); field(direction, dn, false); field(status, sn, false); field(when, strlen(when), false);
		field(peer, pn, false); field(stand_in ? "" : body, stand_in ? 0 : bn, true);
		for (size_t i = 0; i < count; i++) {                         /* every attachment, in order */
			field(ident, idn, false); field("part", 4, false); field(parts[i].type, strlen(parts[i].type), false);
			field(parts[i].name, strlen(parts[i].name), false); field(parts[i].path, strlen(parts[i].path), false);
			field("", 0, true);
		}
		for (size_t i = 0; i < count; i++) { free(parts[i].type); free(parts[i].name); free(parts[i].path); }
		free(parts); free(ident);
	}
	if (rc != SQLITE_DONE) hand_over();
	sqlite3_finalize(st); free(before_id);
}

static bool identifier(const char *s)
{
	size_t n = strlen(s);
	if (n != 32 && n != 64) return false;
	for (size_t i = 0; i < n; i++) if (!((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f'))) return false;
	return true;
}

int main(int argc, char **argv)
{
	saved_argv = argv;
	if (argc >= 2 && !strcmp(argv[1], "threads-ui") && argc <= 3) {
		long long offset = 0;
		if (argc == 3) {
			char *end; errno = 0; offset = strtoll(argv[2], &end, 10);
			if (errno || *end || !*argv[2] || offset < 0) hand_over();   /* flip-message says why */
		}
		open_and_check();
		threads_ui(offset);
	} else if (argc >= 3 && !strcmp(argv[1], "thread-ui")) {
		const char *thread = argv[2], *before = NULL; bool parts = false;
		for (int i = 3; i < argc; i++) {
			if (!strcmp(argv[i], "--parts")) parts = true;
			else if (!before) before = argv[i];
			else hand_over();
		}
		if (!identifier(thread) || (before && !identifier(before))) hand_over();
		open_and_check();
		thread_ui(thread, before, parts);
	} else {
		hand_over();                                                   /* anything else is flip-message's */
	}
	sqlite3_exec(db, "COMMIT", NULL, NULL, NULL);
	sqlite3_close(db);
	return fflush(stdout) ? 1 : 0;
}
