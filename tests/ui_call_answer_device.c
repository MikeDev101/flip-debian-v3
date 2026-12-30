/* Run the incoming call and the answer action against mocked job replies. */
#include "../build/gui/flipui.h"
static void capture_call_job(const char *const argv[],job_cb cb,void *user,bool finish);
#define job_run_argv capture_call_job
#include "../build/gui/apps.c"
#undef job_run_argv
#include <assert.h>
static job_cb submitted_end;
static void *submitted_end_user;
static void capture_call_job(const char *const argv[],job_cb cb,void *user,bool finish)
{
 if(!strcmp(argv[0],"flip-call") && argv[1] && !strcmp(argv[1],"hangup")){
  assert(cb==call_end_done);submitted_end=cb;submitted_end_user=user;
 }
 job_run_argv(argv,cb,user,finish);
}

static void tap(int key)
{
	shell_key(key, 1);
	shell_key(key, 0);
}

static void expect_answering(const char *right)
{
	assert(call_answer_until);
	assert(!strcmp(lv_label_get_text(call_state_label), "Connecting..."));
	assert(!*call_page->sk_left && !*call_page->sk_mid && !strcmp(call_page->sk_right, right));
}

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	plat_init();
	shell_init();
	apps_start();
	shell_key(K_LID, 0);
	update_call(4, "+15550100101", NULL);
	assert(!strcmp(call_page->sk_mid, "Answer"));
	tap(K_OK);
	assert(call_pending == 2);
	expect_answering("End");

	if (getenv("FLIPUI_CALL_ANSWER_PREVIEW")) {
		while (plat_exit_code < 0) {
			lv_timer_handler();
			plat_poll(20);
		}
		shell_shutdown();
		plat_shutdown();
		return 0;
	}

	update_call(4, "+15550100101", NULL);
	expect_answering("End");
	call_action_done(0, "", (void *)call_generation);
	assert(!call_pending);
	expect_answering("End");
	tap(K_OK);
	assert(!call_pending);
	tap(K_SOFT_RIGHT);
	assert(call_ending);
	expect_answering("");
	assert(submitted_end);submitted_end(1, "", submitted_end_user);
	expect_answering("End");
	update_call(0, "+15550100101", NULL);
	assert(!call_answer_until && !strcmp(call_page->sk_mid, "Speaker"));

	update_call(4, "+15550100101", NULL);
	tap(K_OK);
	assert(call_pending == 2);
	call_action_done(1, "", (void *)call_generation);
	assert(!call_answer_until && !strcmp(call_page->sk_mid, "Answer"));
	tap(K_OK);
	call_action_done(0, "", (void *)call_generation);
	call_answer_until = plat_now_ms() - 1;
	apps_tick();
	assert(!call_answer_until && !strcmp(call_page->sk_mid, "Answer"));
	shell_shutdown();
	plat_shutdown();
	puts("Incoming answer pending, duplicate indication, End, connected, failure and timeout: OK");
}
