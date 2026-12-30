/* Native ARM LVGL keypad & modal fixture for Bluetooth PIN/passkey pairing.
 *
 * Uses a real AF_UNIX SOCK_SEQPACKET socketpair attached to platform.c's
 * poll() loop; no host or handset commands are executed.
 * Also renders synthetic light/dark captures when FLIP_BT_PAIR_PREVIEW is set.
 */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "flipui.h"
#include "../bt_pair_proto.h"

static void test_job(const char *const argv[], job_cb cb, void *user, bool finish);
static void test_cancel(void *user);
static void test_toast(const char *text);
static bool test_open_pair_transport(uint64_t op_id, const char *address, int *out_fd, pid_t *out_pid);

#include "shell.c"
#define job_run_argv test_job
#define job_cancel_user test_cancel
#define shell_toast test_toast
#define shell_toast_outcome test_toast
#define BT_PAIR_TRANSPORT_HOOK 1
#define bt_pair_open_transport test_open_pair_transport
#include "apps.c"
#undef shell_toast
#undef shell_toast_outcome

struct pending_job {
	job_cb cb;
	void  *user;
	bool   active;
	bool   finish;
	char   cmd[220];
};

static struct pending_job jobs_q[128];
static unsigned jobs_n;
static char last_toast[96];
static bool render_toasts;
static int agent_end_fd = -1;

static void test_toast(const char *text)
{
	snprintf(last_toast, sizeof last_toast, "%s", text ? text : "");
	if (render_toasts && text)
		shell_toast(text);
}

static void test_job(const char *const argv[], job_cb cb, void *user, bool finish)
{
	assert(jobs_n < 128 && argv && argv[0]);
	struct pending_job *j = &jobs_q[jobs_n++];
	memset(j, 0, sizeof *j);
	j->cb = cb;
	j->user = user;
	j->active = true;
	j->finish = finish;
	for (unsigned i = 0; argv[i]; i++) {
		size_t used = strlen(j->cmd);
		snprintf(j->cmd + used, sizeof j->cmd - used, "%s%s", i ? " " : "", argv[i]);
	}
}

static void complete_job(unsigned idx, int status, const char *out)
{
	assert(idx < jobs_n && jobs_q[idx].active);
	struct pending_job copy = jobs_q[idx];
	jobs_q[idx].active = false;
	if (copy.cb)
		copy.cb(status, out, copy.user);
}

static void test_cancel(void *user)
{
	for (unsigned i = 0; i < jobs_n; i++) {
		if (jobs_q[i].active && jobs_q[i].user == user)
			complete_job(i, 130, "");
	}
}

static bool test_open_pair_transport(uint64_t op_id, const char *address, int *out_fd, pid_t *out_pid)
{
	(void)op_id;
	(void)address;
	if (agent_end_fd >= 0) {
		close(agent_end_fd);
		agent_end_fd = -1;
	}
	int sv[2];
	if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, sv) < 0)
		return false;
	*out_fd = sv[0];
	*out_pid = -1;
	agent_end_fd = sv[1];
	return true;
}

static void pump(void)
{
	lv_timer_handler();
	plat_poll(0);
	lv_timer_handler();
}

static void key_tap(int code)
{
	shell_key(code, 1);
	shell_key(code, 0);
	pump();
}

static void go_home_clean(void)
{
	key_tap(K_POWER);
	assert(page_top() && !page_top()->title[0]);
}

static bool obj_shown(const lv_obj_t *o)
{
	return o && !lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN);
}

static void agent_recv_msg(struct bt_pair_msg *out)
{
	assert(agent_end_fd >= 0);
	ssize_t n = recv(agent_end_fd, out, sizeof *out, MSG_DONTWAIT | MSG_TRUNC);
	assert(n == (ssize_t)sizeof *out);
	assert(bt_msg_validate(out, (size_t)n));
}

static void agent_send_msg(const struct bt_pair_msg *m)
{
	assert(agent_end_fd >= 0);
	ssize_t n = send(agent_end_fd, m, sizeof *m, MSG_NOSIGNAL);
	assert(n == (ssize_t)sizeof *m);
	pump();
}

static const char synthetic_peers[] =
	"02:00:00:00:00:01\tconnected\tTravel headphones\n"
	"02:00:00:00:00:02\tpaired\tPocket speaker\n"
	"02:00:00:00:00:03\tavailable\tCar stereo\n"
	"02:00:00:00:00:04\tavailable\tOffice headset\n";

static void open_bt_with_peers(void)
{
	app_bt();
	complete_job(jobs_n - 1, 0, "");
	complete_job(jobs_n - 1, 0, "");
	assert(!strcmp(jobs_q[jobs_n - 1].cmd, "flip-bt-peers list"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();
}

static uint64_t start_pair_focused_row(const char *expected_addr)
{
	last_toast[0] = '\0';
	key_tap(K_OK);
	struct bt_pair_msg start;
	agent_recv_msg(&start);
	assert(start.type == BT_MSG_START);
	assert(!strcmp(start.address, expected_addr));
	assert(bt_pair.op_id == start.op_id);
	return start.op_id;
}

static void setup_preview_scene(const char *scene)
{
	render_toasts = true;
	open_bt_with_peers();
	key_tap(K_DOWN);
	key_tap(K_DOWN);
	uint64_t op_id = start_pair_focused_row("02:00:00:00:00:03");
	if (!strcmp(scene, "busy"))
		return;

	struct bt_pair_msg p;
	bt_msg_init(&p, BT_MSG_PROMPT, op_id, "02:00:00:00:00:03");
	p.req_id = 1;
	if (!strcmp(scene, "confirm")) {
		p.prompt_kind = BT_PROMPT_CONFIRM_PASSKEY;
		strcpy(p.peer_name, "Car stereo");
		strcpy(p.secret, "482910");
		agent_send_msg(&p);
	} else if (!strcmp(scene, "authorize")) {
		p.prompt_kind = BT_PROMPT_AUTHORIZE_PAIRING;
		strcpy(p.peer_name, "Pocket speaker");
		agent_send_msg(&p);
	} else if (!strcmp(scene, "display")) {
		p.prompt_kind = BT_PROMPT_DISPLAY_PASSKEY;
		p.entered = 3;
		strcpy(p.peer_name, "Wireless keyboard");
		strcpy(p.secret, "739204");
		agent_send_msg(&p);
	} else if (!strcmp(scene, "passkey-empty")) {
		p.prompt_kind = BT_PROMPT_ENTER_PASSKEY;
		strcpy(p.peer_name, "Office headset");
		agent_send_msg(&p);
	} else if (!strcmp(scene, "passkey")) {
		p.prompt_kind = BT_PROMPT_ENTER_PASSKEY;
		strcpy(p.peer_name, "Office headset");
		agent_send_msg(&p);
		key_tap(K_1 + 3); /* 4 */
		key_tap(K_1 + 7); /* 8 */
		key_tap(K_1 + 1); /* 2 */
		key_tap(K_1 + 8); /* 9 */
		key_tap(K_1);     /* 1 */
		key_tap(K_0);     /* 0 */
	} else if (!strcmp(scene, "pin")) {
		p.prompt_kind = BT_PROMPT_ENTER_PIN;
		strcpy(p.peer_name, "Hands-free kit");
		agent_send_msg(&p);
		key_tap(K_1 + 6); /* 7 */
		key_tap(K_1 + 2); /* 3 */
		key_tap(K_1 + 8); /* 9 */
		key_tap(K_1 + 1); /* 2 */
	} else if (!strcmp(scene, "rejected")) {
		struct bt_pair_msg r;
		bt_msg_init(&r, BT_MSG_RESULT, op_id, "02:00:00:00:00:03");
		r.available = 1;
		r.outcome = BT_OUTCOME_REJECTED;
		agent_send_msg(&r);
		complete_job(jobs_n - 1, 0, synthetic_peers);
		pump();
	}
}

static void run_all_assertions(void)
{
	/* T1: Six-digit comparison (accept, op_id ACK, typed Bonded+Trusted -> Paired). */
	open_bt_with_peers();
	key_tap(K_DOWN);
	key_tap(K_DOWN);
	assert(!strcmp(lv_label_get_text(sk_m), "Pair"));
	uint64_t op1 = start_pair_focused_row("02:00:00:00:00:03");
	assert(obj_shown(busy_box) && !strcmp(lv_label_get_text(sk_r), "Cancel"));

	struct bt_pair_msg pr;
	bt_msg_init(&pr, BT_MSG_PROMPT, op1, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_CONFIRM_PASSKEY;
	strcpy(pr.peer_name, "Car stereo");
	strcpy(pr.secret, "042819");
	agent_send_msg(&pr);

	assert(!strcmp(page_top()->title, "Pair with device?"));
	assert(!strcmp(lv_label_get_text(sk_l), ""));
	assert(!strcmp(lv_label_get_text(sk_m), "Pair"));
	assert(!strcmp(lv_label_get_text(sk_r), "Cancel"));

	key_tap(K_OK);
	struct bt_pair_msg act;
	agent_recv_msg(&act);
	assert(act.type == BT_MSG_ACTION && act.op_id == op1 && act.req_id == 1);
	assert(act.action == BT_ACTION_ACCEPT && act.action_seq == 1);
	assert(bt_pair.pending_action_seq == 1);

	struct bt_pair_msg ack;
	bt_msg_init(&ack, BT_MSG_ACK, op1, "02:00:00:00:00:03");
	ack.req_id = 1;
	ack.action_seq = act.action_seq;
	ack.ack_status = BT_ACK_APPLIED;
	agent_send_msg(&ack);
	assert(bt_pair.pending_action_seq == 0 && bt_pair.last_acked_seq == 1);

	struct bt_pair_msg res;
	bt_msg_init(&res, BT_MSG_RESULT, op1, "02:00:00:00:00:03");
	res.available = 1;
	res.paired = 1;
	res.bonded = 1;
	res.trusted = 1;
	res.outcome = BT_OUTCOME_PAIRED;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Paired"));
	assert(!strcmp(jobs_q[jobs_n - 1].cmd, "flip-bt-peers list"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* T2: Passkey entry (6 digits required, Erase vs Cancel, state_dump secret hygiene). */
	uint64_t op2 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op2, "02:00:00:00:00:03");
	pr.req_id = 2;
	pr.prompt_kind = BT_PROMPT_ENTER_PASSKEY;
	strcpy(pr.peer_name, "Office headset");
	agent_send_msg(&pr);

	assert(!strcmp(page_top()->title, "Office headset"));
	assert(obj_shown(input_badge) && !strcmp(lv_label_get_text(input_badge), "123"));
	assert(!strcmp(lv_label_get_text(sk_m), "") && !strcmp(lv_label_get_text(sk_r), "Cancel"));

	/* 5 digits: OK cannot submit yet, right softkey is Erase. */
	for (int d = 0; d < 5; d++)
		key_tap(K_1 + d); /* 12345 */
	assert(!strcmp(lv_label_get_text(sk_m), "") && !strcmp(lv_label_get_text(sk_r), "Erase"));
	key_tap(K_OK);
	assert(recv(agent_end_fd, &act, sizeof act, MSG_DONTWAIT) < 0 && errno == EAGAIN);

	/* Erase 5th digit, then type 9 and 0 -> 123490 (6 digits). */
	key_tap(K_SOFT_RIGHT);
	key_tap(K_1 + 8);
	key_tap(K_0);
	assert(!strcmp(lv_label_get_text(sk_m), "Pair") && !strcmp(lv_label_get_text(sk_r), "Erase"));

	/* Verify state_dump never logs secret passkey digits even in fakefb+mock mode! */
	char dump_path[] = "/tmp/flip-bt-dump-XXXXXX";
	int dfd = mkstemp(dump_path);
	assert(dfd >= 0);
	close(dfd);
	setenv("FLIPUI_STATE_DUMP", dump_path, 1);
	state_dump("passkey-entry");
	unsetenv("FLIPUI_STATE_DUMP");
	FILE *df = fopen(dump_path, "r");
	assert(df != NULL);
	char dump_json[4096] = "";
	size_t dn = fread(dump_json, 1, sizeof dump_json - 1, df);
	dump_json[dn] = '\0';
	fclose(df);
	unlink(dump_path);
	assert(strstr(dump_json, "\"secret\":true") != NULL);
	assert(strstr(dump_json, "123490") == NULL);

	key_tap(K_OK);
	agent_recv_msg(&act);
	assert(act.action == BT_ACTION_SUBMIT_PASSKEY && !strcmp(act.secret, "123490"));
	bt_msg_init(&ack, BT_MSG_ACK, op2, "02:00:00:00:00:03");
	ack.req_id = 2;
	ack.action_seq = act.action_seq;
	ack.ack_status = BT_ACK_APPLIED;
	agent_send_msg(&ack);
	bt_msg_init(&res, BT_MSG_RESULT, op2, "02:00:00:00:00:03");
	res.available = 1;
	res.paired = 1;
	res.bonded = 1;
	res.connected = 1;
	res.trusted = 1;
	res.outcome = BT_OUTCOME_CONNECTED;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Connected"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* T3: Legacy PIN entry (starts in 123 digits, # switches to abc, submits alphanumeric). */
	uint64_t op3 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op3, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_ENTER_PIN;
	strcpy(pr.peer_name, "Hands-free kit");
	agent_send_msg(&pr);
	assert(!strcmp(lv_label_get_text(input_badge), "123"));
	key_tap(K_1 + 6); /* '7' */
	key_tap(K_1 + 2); /* '3' */
	key_tap(K_POUND); /* 123 -> T9 -> skipped on password field -> abc! */
	assert(!strcmp(lv_label_get_text(input_badge), "abc"));
	key_tap(K_1 + 1); /* 'a' in multi-tap */
	key_tap(K_OK);
	agent_recv_msg(&act);
	assert(act.action == BT_ACTION_SUBMIT_PIN && !strcmp(act.secret, "73a"));
	bt_msg_init(&res, BT_MSG_RESULT, op3, "02:00:00:00:00:03");
	res.available = 1;
	res.paired = 1;
	res.bonded = 1;
	res.trusted = 1;
	res.outcome = BT_OUTCOME_PAIRED;
	agent_send_msg(&res);
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* T4: Display-only code progress update + Acknowledgement explicit Reject. */
	uint64_t op4 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op4, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_DISPLAY_PASSKEY;
	pr.entered = 0;
	strcpy(pr.peer_name, "Wireless keyboard");
	strcpy(pr.secret, "739204");
	agent_send_msg(&pr);
	assert(!strcmp(page_top()->title, "Pairing code"));
	assert(!strcmp(lv_label_get_text(sk_m), "") && !strcmp(lv_label_get_text(sk_r), "Cancel"));
	pr.entered = 4;
	agent_send_msg(&pr);
	assert(lv_bar_get_value(bt_pair.prompt_ctx->progress) == 4);

	/* Switch to authorization prompt and reject with Cancel softkey. */
	bt_msg_init(&pr, BT_MSG_PROMPT, op4, "02:00:00:00:00:03");
	pr.req_id = 2;
	pr.prompt_kind = BT_PROMPT_AUTHORIZE_PAIRING;
	strcpy(pr.peer_name, "Wireless keyboard");
	agent_send_msg(&pr);
	assert(!strcmp(page_top()->title, "Pair with device?") && !strcmp(lv_label_get_text(sk_m), "Pair"));
	key_tap(K_SOFT_RIGHT);
	agent_recv_msg(&act);
	assert(act.action == BT_ACTION_REJECT && act.req_id == 2);
	bt_msg_init(&res, BT_MSG_RESULT, op4, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_REJECTED;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Pairing rejected"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* T5: Bounded/malformed/late/wrong-op/wrong-peer discard & two pair requests guard. */
	uint64_t op5 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op5, "02:00:00:00:00:03");
	pr.req_id = 5;
	pr.prompt_kind = BT_PROMPT_CONFIRM_PASSKEY;
	strcpy(pr.peer_name, "Car stereo");
	strcpy(pr.secret, "555666");
	agent_send_msg(&pr);

	unsigned disc0 = bt_pair.discarded_messages;
	/* Attempt a second pair request while op5 is active -> refused with "Bluetooth busy"! */
	struct bt_context *btc = bt_pair.owner;
	lv_obj_send_event(btc->rows[3].object, LV_EVENT_CLICKED, NULL);
	assert(!strcmp(last_toast, "Bluetooth busy") && bt_pair.op_id == op5);

	/* 1. Oversized 300-byte datagram */
	uint8_t big[300] = {0};
	memcpy(big, &pr, sizeof pr);
	assert(send(agent_end_fd, big, sizeof big, MSG_NOSIGNAL) == (ssize_t)sizeof big);
	pump();
	/* 2. Truncated 16-byte datagram */
	assert(send(agent_end_fd, big, 16, MSG_NOSIGNAL) == 16);
	pump();
	/* 3. Wrong op_id prompt */
	struct bt_pair_msg bad = pr;
	bad.op_id = op5 + 77;
	strcpy(bad.secret, "999999");
	agent_send_msg(&bad);
	/* 4. Wrong peer address prompt */
	bad = pr;
	strcpy(bad.address, "02:00:00:00:00:04");
	agent_send_msg(&bad);
	/* 5. Stale req_id PROMPT_CANCEL */
	bt_msg_init(&bad, BT_MSG_PROMPT_CANCEL, op5, "02:00:00:00:00:03");
	bad.req_id = 999;
	agent_send_msg(&bad);
	/* 6. Unsolicited future action_seq ACK */
	bt_msg_init(&bad, BT_MSG_ACK, op5, "02:00:00:00:00:03");
	bad.action_seq = 999;
	bad.ack_status = BT_ACK_APPLIED;
	agent_send_msg(&bad);
	/* 7. Wrong-peer RESULT */
	bt_msg_init(&bad, BT_MSG_RESULT, op5, "02:00:00:00:00:04");
	bad.available = 1;
	bad.outcome = BT_OUTCOME_PAIRED;
	agent_send_msg(&bad);

	assert(bt_pair.discarded_messages == disc0 + 7);
	assert(bt_pair.op_id == op5 && bt_pair.active_req_id == 5);
	assert(!strcmp(page_top()->title, "Pair with device?"));

	/* T6a: Cancel through Back (even on non-empty PIN field and on dialog). */
	key_tap(K_BACK);
	agent_recv_msg(&act);
	assert(act.action == BT_ACTION_CANCEL_OP && act.cancel_reason == BT_CANCEL_BACK);
	bt_msg_init(&res, BT_MSG_RESULT, op5, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_CANCELLED;
	res.cancel_reason = BT_CANCEL_BACK;
	agent_send_msg(&res);
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* T6b: Cancel through End (K_POWER -> Home), followed by a second pair request (op_id isolation). */
	uint64_t op6 = start_pair_focused_row("02:00:00:00:00:03");
	assert(op6 > op5);
	bt_msg_init(&pr, BT_MSG_PROMPT, op6, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_ENTER_PIN;
	strcpy(pr.peer_name, "Car stereo");
	agent_send_msg(&pr);
	key_tap(K_1); /* type 1 digit before pressing End */
	go_home_clean();
	agent_recv_msg(&act);
	assert(act.op_id == op6 && act.action == BT_ACTION_CANCEL_OP && act.cancel_reason == BT_CANCEL_END);
	bt_msg_init(&res, BT_MSG_RESULT, op6, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_CANCELLED;
	res.cancel_reason = BT_CANCEL_END;
	agent_send_msg(&res);

	/* T6c: Covered by incoming call -> cancels immediately with BT_CANCEL_INCOMING_CALL! */
	open_bt_with_peers();
	key_tap(K_DOWN);
	key_tap(K_DOWN);
	uint64_t op7 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op7, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_CONFIRM_PASSKEY;
	strcpy(pr.peer_name, "Car stereo");
	strcpy(pr.secret, "112233");
	agent_send_msg(&pr);
	assert(!strcmp(page_top()->title, "Pair with device?"));

	update_call(4, "+15550100200", NULL);
	pump();
	assert(!strcmp(page_top()->title, "Incoming call"));
	agent_recv_msg(&act);
	assert(act.op_id == op7 && act.action == BT_ACTION_CANCEL_OP &&
	       act.cancel_reason == BT_CANCEL_INCOMING_CALL);

	bt_msg_init(&res, BT_MSG_RESULT, op7, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_CANCELLED;
	res.cancel_reason = BT_CANCEL_INCOMING_CALL;
	agent_send_msg(&res);
	complete_job(jobs_n - 1, 0, synthetic_peers);
	update_call(-1, "", NULL);
	if (!strcmp(page_top()->title, "Incoming call") || !strcmp(page_top()->title, "Call"))
		page_pop();
	pump();
	assert(!strcmp(page_top()->title, "Bluetooth"));

	/* T6d: Lid shut -> cancels immediately with BT_CANCEL_LID_CLOSED! */
	uint64_t op8 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op8, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_ENTER_PASSKEY;
	strcpy(pr.peer_name, "Car stereo");
	agent_send_msg(&pr);
	shell_key(K_LID, 1);
	pump();
	agent_recv_msg(&act);
	assert(act.op_id == op8 && act.action == BT_ACTION_CANCEL_OP &&
	       act.cancel_reason == BT_CANCEL_LID_CLOSED);
	bt_msg_init(&res, BT_MSG_RESULT, op8, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_CANCELLED;
	res.cancel_reason = BT_CANCEL_LID_CLOSED;
	agent_send_msg(&res);
	complete_job(jobs_n - 1, 0, synthetic_peers);
	shell_key(K_LID, 0);
	pump();
	assert(!strcmp(page_top()->title, "Bluetooth"));

	/* T7: Daemon restart & typed-property authority (not-saved, paired-untrusted, timed-out). */
	uint64_t op9 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&pr, BT_MSG_PROMPT, op9, "02:00:00:00:00:03");
	pr.req_id = 1;
	pr.prompt_kind = BT_PROMPT_CONFIRM_PASSKEY;
	strcpy(pr.peer_name, "Car stereo");
	strcpy(pr.secret, "778899");
	agent_send_msg(&pr);

	struct bt_pair_msg pcancel;
	bt_msg_init(&pcancel, BT_MSG_PROMPT_CANCEL, op9, "02:00:00:00:00:03");
	pcancel.req_id = 1;
	pcancel.cancel_reason = BT_CANCEL_DAEMON_RESTART;
	agent_send_msg(&pcancel);
	assert(!strcmp(page_top()->title, "Bluetooth") && obj_shown(busy_box));

	bt_msg_init(&res, BT_MSG_RESULT, op9, "02:00:00:00:00:03");
	res.available = 0;
	res.outcome = BT_OUTCOME_UNAVAILABLE;
	res.cancel_reason = BT_CANCEL_DAEMON_RESTART;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Bluetooth state unavailable"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* Typed Bonded=false with Paired=true -> "Pairing not saved" (never "Paired"). */
	uint64_t op10 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&res, BT_MSG_RESULT, op10, "02:00:00:00:00:03");
	res.available = 1;
	res.paired = 1;
	res.bonded = 0;
	res.outcome = BT_OUTCOME_NOT_SAVED;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Pairing not saved"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* Typed Bonded=true, Trusted=false -> "Paired, trust unavailable". */
	uint64_t op11 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&res, BT_MSG_RESULT, op11, "02:00:00:00:00:03");
	res.available = 1;
	res.paired = 1;
	res.bonded = 1;
	res.trusted = 0;
	res.outcome = BT_OUTCOME_PAIRED_UNTRUSTED;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Paired, trust unavailable"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	pump();

	/* Prompt timeout -> "Pairing timed out". */
	uint64_t op12 = start_pair_focused_row("02:00:00:00:00:03");
	bt_msg_init(&res, BT_MSG_RESULT, op12, "02:00:00:00:00:03");
	res.available = 1;
	res.outcome = BT_OUTCOME_TIMED_OUT;
	res.cancel_reason = BT_CANCEL_TIMEOUT;
	agent_send_msg(&res);
	assert(!strcmp(last_toast, "Pairing timed out"));
	complete_job(jobs_n - 1, 0, synthetic_peers);
	go_home_clean();

	puts("Bluetooth pairing UI fixture: confirm, passkey, PIN, display, authorize, reject, Back/End/call/lid cancel, daemon restart, two requests, bounded/stale/wrong-peer discard, secret hygiene & typed results: OK");
}

int main(void)
{
	plat_init();
	shell_init();
	apps_start();
	shell_key(K_LID, 0);

	const char *scene = getenv("FLIP_BT_PAIR_PREVIEW");
	if (scene && scene[0]) {
		setup_preview_scene(scene);
		while (plat_exit_code < 0) {
			lv_timer_handler();
			plat_poll(10);
		}
	} else {
		run_all_assertions();
	}

	if (agent_end_fd >= 0) {
		close(agent_end_fd);
		agent_end_fd = -1;
	}
	shell_shutdown();
	plat_shutdown();
	return 0;
}
