/* The sounds a person chooses from: the shipped ringtones (1 to FLIP_TONES), the ones added from files (TONE_ADDED on;
 * tools/ux/tones/flip-tone makes and removes them), and the tones for messages. Every setting that holds a ringtone holds
 * its number. Also the system's own sounds: the lid, starting, turning off. */
#include "flipui.h"
#include "../../tools/platform/settings/flip_read_setting.h"
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define SHIPPED "/usr/share/flip"
#define MESSAGE_TONES 32
static const char *const shipped[FLIP_TONES] = {"Rotary", "Kitchen Bell", "Pocket 8-bit"};
static const char *added_dir(void) { const char *d = getenv("FLIP_TONES_DIR"); return d ? d : "/var/lib/flip/tones"; }

/* The sound NUMBER: its file and name (either may be NULL); false: there is none (0, or removed) */
bool tone_get(int number, bool brief, char *path, size_t path_size, char *name, size_t name_size)
{
	char file[256];
	if (number >= 1 && number <= FLIP_TONES) {
		if (path) snprintf(path, path_size, SHIPPED "/ringtones/%d.wav", number);
		if (name) snprintf(name, name_size, "%s", shipped[number - 1]);
		return true;
	}
	if (number < TONE_ADDED || number > TONE_LAST) return false;
	char text[TONE_NAME] = "";
	snprintf(file, sizeof file, "%s/%d.name", added_dir(), number);
	FILE *f = fopen(file, "re");
	if (!f) return false;
	if (!fgets(text, sizeof text, f)) text[0] = 0;
	fclose(f);
	text[strcspn(text, "\n")] = 0;
	if (path) snprintf(path, path_size, "%s/%d%s.wav", added_dir(), number, brief ? ".short" : "");
	if (name) snprintf(name, name_size, "%s", text[0] ? text : "Sound");
	return true;
}
int tone_of(const char *path)
{
	int number = 0, end = 0; char want[192];
	const char *name = strrchr(path, '/');
	if (!name || sscanf(name, "/%d.wav%n", &number, &end) != 1 || !end || name[end]) return 0;
	snprintf(want, sizeof want, "%s/%d.wav", number <= FLIP_TONES ? SHIPPED "/ringtones" : added_dir(), number);
	return strcmp(path, want) ? 0 : number;
}
int tone_or(int number, int otherwise) { return !number || tone_get(number, false, NULL, 0, NULL, 0) ? number : otherwise; }

/* The sounds from FIRST on as rows of a list, added after its COUNT; NUMBERS says which is where. The texts are this
 * function's until its next call (page_sound_picker copies them). */
unsigned tone_rows(struct page_sound *rows, int *numbers, unsigned count, int first, bool brief)
{
	static char names[TONES_MAX][TONE_NAME], paths[TONES_MAX][160];
	unsigned used = 0;
	for (int n = first; n <= TONE_LAST && used < TONES_MAX; n++) {
		if (!tone_get(n, brief, paths[used], sizeof paths[0], names[used], sizeof names[0])) continue;
		rows[count] = (struct page_sound){names[used], paths[used]};
		numbers[count++] = n; used++;
	}
	return count;
}

/* ---- Message tone: "none", a file's name in one of the folders, or the number of an added sound (stored as text) ---- */
static char message_names[MESSAGE_TONES][24];
static unsigned message_count;
/* the stock phone's tones where its media is (TCL), and this system's own */
static bool message_folder(unsigned at, const char **folder)
{
	const char *only = getenv("FLIP_MESSAGE_TONES");
	*folder = only ? only : at ? SHIPPED "/sounds/notifications" : "/opt/android/media/notifications";
	return at < (only ? 1u : 2u);
}
static bool name_safe(const char *name)                 /* letters and digits only: it becomes a path */
{
	return name[0] && !name[strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")];
}
static bool message_file(const char *name, char *out, size_t size)
{
	if (name[strspn(name, "0123456789")] == 0) return tone_get(atoi(name), true, out, size, NULL, 0);
	const char *folder;
	for (unsigned at = 0; message_folder(at, &folder); at++) {
		int n = snprintf(out, size, "%s/%s.wav", folder, name);
		if (n > 0 && (size_t)n < size && !access(out, R_OK)) return true;
	}
	return false;
}
static int name_order(const void *a, const void *b) { return strcmp(a, b); }
static void message_names_load(void)
{
	const char *folder;
	message_count = 0;
	for (unsigned at = 0; message_folder(at, &folder); at++) {
		DIR *d = opendir(folder);
		for (struct dirent *e; d && (e = readdir(d)) && message_count < MESSAGE_TONES;) {
			char *name = message_names[message_count];
			size_t n = strlen(e->d_name);
			if (n < 5 || n - 4 >= sizeof message_names[0] || strcmp(e->d_name + n - 4, ".wav")) continue;
			memcpy(name, e->d_name, n - 4); name[n - 4] = 0;
			if (!name_safe(name) || !name[strspn(name, "0123456789")]) continue;
			bool twice = false;
			for (unsigned i = 0; i < message_count; i++) twice |= !strcmp(message_names[i], name);
			message_count += !twice;
		}
		if (d) closedir(d);
	}
	qsort(message_names, message_count, sizeof message_names[0], name_order);
}
/* The choice in force: "none", or a tone that is there. The default is stock's (ro.config.notification_sound=Success.ogg),
 * else ours; it also stands in for one that is gone. */
static bool message_choice(char name[32], char *path, size_t size)
{
	char file[512];
	if (!settings_path("message_tone", file, sizeof file) || !flip_read_setting_text(file, name, 32)) name[0] = 0;
	if (!strcmp(name, "none")) return false;
	return (name_safe(name) && message_file(name, path, size)) || message_file(strcpy(name, "Success"), path, size) ||
	       message_file(strcpy(name, "Chime"), path, size);
}
bool message_tone_path(char *out, size_t size) { char name[32]; return message_choice(name, out, size); }
void message_tone_label(char *out, size_t size)
{
	char name[32], path[512];
	if (!message_choice(name, path, sizeof path)) snprintf(out, size, "Off");
	else if (!tone_get(atoi(name), true, NULL, 0, out, size)) snprintf(out, size, "%s", name);
}
static int message_numbers[MESSAGE_TONES + TONES_MAX + 1];
static bool message_chosen(unsigned row, void *user)
{
	(void)user;
	char number[16];
	if (row > message_count) snprintf(number, sizeof number, "%d", message_numbers[row]);
	return settings_write_text("message_tone", !row ? "none" : row <= message_count ? message_names[row - 1] : number);
}
static void message_added(int number, void *user) { (void)user; char text[16]; snprintf(text, sizeof text, "%d", number); settings_write_text("message_tone", text); }
void message_tone_open(void)
{
	static char paths[MESSAGE_TONES][160];
	struct page_sound rows[MESSAGE_TONES + TONES_MAX + 1] = {{"Off", NULL}};
	char current[32], path[512];
	message_names_load();
	if (!message_choice(current, path, sizeof path)) snprintf(current, sizeof current, "none");
	unsigned selected = 0;
	for (unsigned i = 0; i < message_count; i++) {
		if (!message_file(message_names[i], paths[i], sizeof paths[0])) paths[i][0] = 0;
		rows[i + 1] = (struct page_sound){message_names[i], paths[i]};
		if (!strcmp(current, message_names[i])) selected = i + 1;
	}
	unsigned count = tone_rows(rows, message_numbers, message_count + 1, TONE_ADDED, true);
	for (unsigned i = message_count + 1; i < count; i++) if (message_numbers[i] == atoi(current)) selected = i;
	page_sound_picker("Message tone", rows, count, selected, message_chosen, NULL);
	page_sound_more("Select", message_added);
}

/* ---- Ringtone ---- */
int ringtone_choice(void) { return tone_or(settings_read_int("call_sound", 1), 1); }
static int ring_numbers[TONES_MAX + 1];
static bool ring_chosen(unsigned row, void *user) { (void)user; return settings_write_int("call_sound", row ? ring_numbers[row] : 0); }
static void ring_added(int number, void *user) { (void)user; settings_write_int("call_sound", number); }
void ringtone_open(void)
{
	struct page_sound rows[TONES_MAX + 1] = {{"Off", NULL}};
	unsigned count = tone_rows(rows, ring_numbers, 1, 1, false), selected = 0;
	for (unsigned i = 1; i < count; i++) if (ring_numbers[i] == ringtone_choice()) selected = i;
	page_sound_picker("Ringtone", rows, count, selected, ring_chosen, NULL);
	page_sound_more("Select", ring_added);
}

/* ---- My sounds: the added ones, to add and remove ---- */
static int my_numbers[TONES_MAX];
static void my_added(int number, void *user) { (void)number; (void)user; my_sounds_open(); }
static void my_removed(int status, const char *output, void *user)
{
	(void)output; (void)user;
	if (status) shell_toast_outcome("Could not remove");
	else if (page_sound_close()) my_sounds_open();
	settings_tick();
}
static void my_remove(void *user)
{
	char number[16]; snprintf(number, sizeof number, "%d", (int)(intptr_t)user);
	const char *args[] = {"flip-tone", "remove", number, NULL};
	job_run_argv(args, my_removed, NULL, true);
}
static bool my_chosen(unsigned row, void *user)
{
	char name[TONE_NAME];
	(void)user;
	if (tone_get(my_numbers[row], false, NULL, 0, name, sizeof name))
		page_confirm_choice("Remove sound?", name, "Remove", my_remove, NULL, (void *)(intptr_t)my_numbers[row], true);
	return false;
}
void my_sounds_open(void)
{
	struct page_sound rows[TONES_MAX];
	page_sound_picker("My sounds", rows, tone_rows(rows, my_numbers, 0, TONE_ADDED, false), TONES_MAX, my_chosen, NULL);    /* none is ticked */
	page_sound_more("Remove", my_added);
}
void my_sounds_label(char *out, size_t size)
{
	struct page_sound rows[TONES_MAX]; int numbers[TONES_MAX];
	unsigned count = tone_rows(rows, numbers, 0, TONE_ADDED, false);
	snprintf(out, size, count ? "%u added" : "None", count);
}

/* A file chosen for "Add sound", made into a sound: one at a time. */
static struct { bool busy; void (*added)(int, void *); void *user; } adding;
static void made(int status, const char *output, void *user)
{
	int number = 0;
	(void)user;
	adding.busy = false;
	if (status || !output || sscanf(output, "OK %d", &number) != 1) {
		shell_toast_outcome(output && strstr(output, "not a sound") ? "Can't play this file" : output && strstr(output, "too many") ? "Too many sounds" :
		                    output && strstr(output, "space") ? "Not enough space" : "Could not add sound");
		return;
	}
	if (page_sound_close()) adding.added(number, adding.user);
	shell_toast_outcome("Sound added");
	settings_tick();
}
static void picked(const char *path, void *user)
{
	(void)user;
	const char *args[] = {"flip-tone", "add", path, NULL};
	adding.busy = true;
	shell_toast("Adding sound");
	job_run_argv(args, made, NULL, true);
}
void tone_add(void (*added)(int number, void *user), void *user)
{
	if (adding.busy) { shell_toast("Adding sound"); return; }
	adding.added = added; adding.user = user;
	media_pick("audio", picked, NULL);
}

/* ---- the system's own sounds: each with its switch, all only while the ringer is on Normal ---- */
bool system_sound_path(const char *setting, const char *name, char *out, size_t size)
{
	const char *folder = getenv("FLIP_SYSTEM_SOUNDS");
	if (!apps_ringer_sounds() || (setting && !settings_read_int(setting, 1))) return false;
	snprintf(out, size, "%s/%s.wav", folder ? folder : SHIPPED "/sounds/system", name);
	return !access(out, R_OK);
}
bool system_sound(const char *setting, const char *name)
{
	char path[256];
	return system_sound_path(setting, name, path, sizeof path) && sound_notify(path);
}
/* The dial pad's tone of a key, in place of its click: two requests for one key would cut each other off. */
static bool key_toned;
bool key_tone(char symbol)
{
	char command[] = "key ?\n";
	if (!settings_read_int("dial_tones", 1)) return false;
	command[4] = symbol;
	return key_toned = plat_audio_control(command);
}
/* A key pressed: the audio service's own click, so that nothing is started for it. Asked for a key of the dial pad once
 * the page has had it (`handled`), and then only if it made no tone; for the others before, as they may stop a ring. */
void key_sound(int code, bool handled)
{
	bool pad = (code >= K_1 && code <= K_0) || code == K_STAR || code == K_POUND, toned = key_toned;
	key_toned = false;
	if (plat_lid_closed() || code == K_VOLUP || code == K_VOLDOWN || pad != handled || toned) return;
	if (settings_read_int("key_sounds", 0) && apps_ringer_sounds() && access("/run/flip-quiet-test", F_OK)) plat_audio_control("key tick\n");
}
/* Once for each start of the phone, not of the interface. The audio service may still be starting. */
static void startup_play(lv_timer_t *timer);
static void startup_played(int status, const char *output, void *user)
{
	static unsigned tries;
	(void)output; (void)user;
	if (!status || status == 2 || ++tries >= 10) return;
	lv_timer_t *again = lv_timer_create(startup_play, 1000, NULL);
	if (again) lv_timer_set_repeat_count(again, 1);
}
static void startup_play(lv_timer_t *timer)
{
	char path[256]; const char *args[] = {"flip-audio-native", "notify", path, NULL};
	(void)timer;
	if (system_sound_path("startup_sound", "startup", path, sizeof path)) job_run_argv(args, startup_played, NULL, true);
}
void startup_sound(void)
{
	int marker = open("/run/flip-ui/started", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
	if (marker < 0) return;
	close(marker);
	startup_play(NULL);
}
