/* The real ARM UI reader (build/gui/apps.c) across a journal rotation written by the real writer
 * (build/tools/flip-journal.h): a record left unread in the journal that gets retired is still handed on, before
 * the records of the new journal, and nothing is handed on twice. Built by tools/build-ui-fixture.sh; run under
 * qemu-arm with FLIPUI_FAKEFB, FLIPUI_MOCK and FLIPUI_EVENTS set. */
#include "../../../build/gui/apps.c"
#define FLIP_JOURNAL_LIMIT 4096
#include "../../../build/tools/flip-journal.h"
#include <assert.h>

static void drain(void)
{
	for (unsigned i = 0; i < 6; i++) plat_poll(10);
}
static long size_of(const char *path)
{
	struct stat st;
	return stat(path, &st) ? -1 : (long)st.st_size;
}
static ino_t inode_of(const char *path)
{
	struct stat st;
	return stat(path, &st) ? 0 : st.st_ino;
}

int main(void)
{
	const char *path = getenv("FLIPUI_EVENTS");
	assert(path && getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	char retired[512];
	assert(snprintf(retired, sizeof retired, "%s.1", path) < (int)sizeof retired);
	unlink(retired);
	assert(!flip_journal_append(path, "+FLIPRADIO: stock backend ready"));
	plat_init();
	shell_init();
	apps_start();
	shell_key(K_LID, 0);
	drain();

	/* Records the reader has seen fill the journal to just under its bound. */
	while (size_of(path) < FLIP_JOURNAL_LIMIT - 120) assert(!flip_journal_append(path, "+FLIPRADIO: filler"));
	drain();
	assert(!call_active && size_of(retired) < 0);

	/* An incoming call is the last record of the old journal; the very next record retires it before the
	 * reader has looked. */
	assert(!flip_journal_append(path, "+FLIPCALL: 4,1,1,\"+15550100101\""));
	while (size_of(retired) < 0) assert(!flip_journal_append(path, "+FLIPRADIO: filler"));
	drain();
	assert(call_active && !strcmp(call_number, "+15550100101"));

	/* The new journal goes on from its start: the call is answered, then ends. */
	assert(!flip_journal_append(path, "+FLIPCALL: 0,1,1,\"+15550100101\""));
	drain();
	assert(call_active && call_state == 0);
	assert(!flip_journal_append(path, "+FLIPCALL: idle"));
	drain();
	assert(!call_active);

	/* A second rotation with nothing unread: the old records are not handed on again (no new call appears). */
	while (size_of(path) < FLIP_JOURNAL_LIMIT - 120) assert(!flip_journal_append(path, "+FLIPRADIO: filler"));
	drain();
	ino_t before = inode_of(retired);
	uintptr_t generation = call_generation;
	while (inode_of(retired) == before) assert(!flip_journal_append(path, "+FLIPRADIO: filler"));
	drain();
	assert(!call_active && call_generation == generation);   /* the answered call was not shown again */

	/* A writer that failed mid-record left a prefix: it is never handed on (not as a call with a cut number), the
	 * next record ends it as a damaged line, and that record is handed on whole. Then the same after a prefix
	 * longer than the reader's line buffer, which the reader is already skipping. */
	char fragment[640] = "123 +FLIPCALL: 4,1,1,\"+1555";
	ino_t current = inode_of(retired);
	for (unsigned round = 0; round < 2; round++) {
		if (round) { memset(fragment, 'x', sizeof fragment - 1); fragment[sizeof fragment - 1] = 0; }
		int raw = open(path, O_WRONLY | O_APPEND);
		assert(raw >= 0 && write(raw, fragment, strlen(fragment)) == (ssize_t)strlen(fragment));
		close(raw);
		drain();
		assert(!call_active);
		assert(!flip_journal_append(path, "+FLIPCALL: 4,1,1,\"+15550100102\""));
		drain();
		assert(call_active && !strcmp(call_number, "+15550100102"));
		assert(!flip_journal_append(path, "+FLIPCALL: idle"));
		drain();
		assert(!call_active);
	}
	assert(inode_of(retired) == current);                    /* all of it in one journal: no rotation in between */
	puts("journal rotation: retired records handed on once; damaged prefixes dropped");
	return 0;
}
