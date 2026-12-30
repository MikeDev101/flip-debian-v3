/* The real ARM interface with the wired jack and the headset button: the stock status-bar icons, the call
 * screen following the route the audio owner chose, closing the lid on a headset call, the button in every call
 * state and without a call, and an unplug pausing what the media viewer plays. Mocked jobs and audio replies;
 * built by tools/build-ui-fixture.sh (excluding apps, shell and media), run under qemu-arm. */
#include "../../../build/gui/apps.c"
#include "../../../build/gui/shell.c"
#include "../../../build/gui/media.c"
#include <assert.h>

static void advance(unsigned ms)
{
	long long end = plat_now_ms() + ms;
	while (plat_now_ms() < end) { lv_timer_handler(); plat_poll(5); }
}
static void mock(const char *name, const char *text)
{
	char path[1024];
	snprintf(path, sizeof path, "%s/%s", getenv("FLIPUI_MOCK"), name);
	FILE *f = fopen(path, "w");
	assert(f && fputs(text, f) >= 0 && !fclose(f));
}
static void audio_reply(const char *text) { mock("flip-audio-control", text); }
/* The commands run since the last call (FLIPUI_JOB_LOG), one per line, then forgotten. */
static char jobs[8192];
static const char *ran(void)
{
	FILE *f = fopen(getenv("FLIPUI_JOB_LOG"), "r+");
	size_t n = f ? fread(jobs, 1, sizeof jobs - 1, f) : 0;
	jobs[n] = 0;
	if (f) { assert(!ftruncate(fileno(f), 0)); fclose(f); }
	return jobs;
}
static void hook(unsigned held_ms)
{
	shell_key(K_HEADSET_HOOK, 1);
	if (held_ms) advance(held_ms);
	shell_key(K_HEADSET_HOOK, 0);
	advance(40);
}
static void plug4(void) { shell_switch(SW_MICROPHONE_INSERT, 1); advance(40); }
static void plug3(void) { shell_switch(SW_HEADPHONE_INSERT, 1); advance(40); }
static void unplug(void) { shell_switch(SW_HEADPHONE_INSERT, 0); shell_switch(SW_MICROPHONE_INSERT, 0); advance(40); }
static bool icon_shown(const void *image)
{
	return !lv_obj_has_flag(headset_icon, LV_OBJ_FLAG_HIDDEN) && lv_image_get_src(headset_icon) == image;
}
static void call(int state) { update_call(state, "+15550100101", NULL); advance(40); }
static void idle(void) { call_event("+FLIPCALL: idle"); advance(40); }

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	plat_init();
	shell_init();
	apps_start();
	shell_key(K_LID, 0);
	advance(100);

	/* 1. The stock status-bar icon: with a microphone, without, and nothing for line out or its mixtures. */
	assert(!shell_headset() && lv_obj_has_flag(headset_icon, LV_OBJ_FLAG_HIDDEN));
	plug4();
	assert(shell_headset() == 4 && icon_shown(&stock_headset_mic_icon));
	unplug();
	assert(!shell_headset() && lv_obj_has_flag(headset_icon, LV_OBJ_FLAG_HIDDEN));
	plug3();
	assert(shell_headset() == 8 && icon_shown(&stock_headset_icon));
	shell_switch(SW_LINEOUT_INSERT, 1);
	assert(!shell_headset() && lv_obj_has_flag(headset_icon, LV_OBJ_FLAG_HIDDEN));
	shell_switch(SW_LINEOUT_INSERT, 0);
	assert(shell_headset() == 8);
	unplug();

	/* 2. Without a headset the button does nothing (nothing can send it); with one, a ringing call is answered
	 *    by a short press and declined by a long one. */
	call(4);
	ran();
	hook(0);
	assert(!call_answer_until && !strstr(ran(), "flip-call"));
	plug4();
	hook(0);
	assert(call_answer_until && strstr(ran(), "flip-call answer"));
	advance(60);
	call(0);
	assert(call_active && call_state == 0 && !call_speaker);
	assert(!strcmp(call_page->sk_mid, "Speaker"));

	/* 3. The call screen follows the audio owner: on the loudspeaker the softkey goes back to the headset; an
	 *    unplug takes the call back to the loudspeaker it was on, a plug-in to the headset. */
	shell_key(K_OK, 1); shell_key(K_OK, 0); advance(60);
	assert(call_speaker && !strcmp(call_page->sk_mid, "Headset"));
	audio_reply("call=2 output=2 volume=70 muted=0 recording=0 paused=0 generation=0 jack=0\nOK\n");
	unplug();
	assert(call_speaker && !strcmp(call_page->sk_mid, "Earpiece"));
	audio_reply("call=4 output=2 volume=70 muted=0 recording=0 paused=0 generation=0 jack=4\nOK\n");
	plug4();
	assert(!call_speaker && !strcmp(call_page->sk_mid, "Speaker"));
	assert(strstr(lv_label_get_text(call_state_label), "Speaker") == NULL);
	audio_reply("OK\n");                                   /* an owner that is not answering changes nothing */
	unplug();
	assert(!call_speaker);
	audio_reply("call=4 output=2 volume=70 muted=0 recording=0 paused=0 generation=0 jack=4\nOK\n");
	plug4();

	/* 4. Closing the lid on a headset call keeps it; the button: long toggles the microphone, short
	 *    ends the call. */
	shell_key(K_LID, 1); advance(40);
	assert(call_active && !call_ending);
	shell_key(K_LID, 0); advance(40);
	ran();
	shell_key(K_HEADSET_HOOK, 1);
	advance(480);
	assert(strstr(ran(), "flip-audio-native mute 1"));         /* acted on while still held */
	shell_key(K_HEADSET_HOOK, 0);
	advance(60);
	assert(call_muted && !call_ending && !strstr(ran(), "flip-call"));   /* and nothing more on release */
	hook(0);
	assert(call_ending && strstr(ran(), "flip-call hangup"));
	idle();
	advance(3100);

	/* 5. Without a headset, closing the lid still ends the call; a long press declines a ringing call; a press cut
	 *    short by an unplug does nothing. */
	unplug();
	call(0);
	shell_key(K_LID, 1); advance(40);
	assert(call_ending);
	shell_key(K_LID, 0);
	idle();
	advance(3100);
	plug3();
	call(4);
	ran();
	hook(480);
	assert(strstr(ran(), "flip-call hangup") && !call_answer_until);
	advance(60);
	idle();
	advance(3100);
	call(4);
	ran();
	shell_key(K_HEADSET_HOOK, 1);
	unplug();
	advance(500);
	shell_key(K_HEADSET_HOOK, 0);
	advance(40);
	assert(!call_answer_until && !strstr(ran(), "flip-call"));
	idle();
	advance(3100);

	/* 6. Media: an unplug shows a playing clip paused (the owner paused it); the button plays it again. */
	char clip[512];
	snprintf(clip, sizeof clip, "%s/clip.wav", getenv("FLIP_FILE_ROOT"));
	mock("flip-media.prepare.clip.wav", "audio/wav\t\t/no/clip-audio.wav\t5000\t\t\n");
	mock("flip-audio-native.--session", "#hang\nSESSION 7\nPLAYING 1\n");
	audio_reply("OK\n");
	plug4();
	media_view_collection(clip, "Clip", "files");
	struct media *c = all_media;
	for (unsigned i = 0; i < 100 && !c->ready; i++) advance(10);
	assert(c->ready);
	shell_key(K_OK, 1); shell_key(K_OK, 0); advance(100);
	audio_progress(0, "SESSION 7\nPLAYING 1\n", c);          /* the owner reports it playing; the job stays */
	assert(c->playing && !c->paused && c->audio_started && !c->audio_waiting);
	unplug();
	advance(60);
	assert(c->playing && c->paused);
	hook(0);                                                   /* no headset: the button cannot be pressed */
	assert(c->paused);
	plug3();
	hook(0);
	advance(60);
	assert(c->playing && !c->paused);
	hook(0);
	advance(60);
	assert(c->paused);
	page_pop();
	advance(60);
	puts("headset: icons, call route, lid, button and media checks passed");
	shell_shutdown();
	plat_shutdown();
	return 0;
}
