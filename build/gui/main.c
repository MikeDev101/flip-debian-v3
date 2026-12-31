/* flip-ui: keypad-driven LVGL GUI for the TCL flip.
 * Exit codes: 0 = restart requested, other = error (flip-session falls back to the recovery console after three
 * quick ones). The Terminal is an app of the GUI (terminal.c). */
#include "flipui.h"
#include <stdio.h>
#include <sys/prctl.h>

/* The shell and app tick (clocks, battery, signal, timeouts, call timer) runs
 *   - once a second while the main display is lit, or while a call has a
 *     per-second deadline (answer timeout, ended page, ring cadence, timer);
 *   - at each wall-clock minute while only the outer display is lit (its clock), and once at the moment
 *     it is due to go dark (shell_outer_deadline);
 *   - otherwise never on a timer.
 * While the main display is dark it also runs after every event (key, lid, radio,
 * data, battery, job, clock set), before the next frame, so whatever the event
 * changed is current. Deadlines are re-derived on every pass: a wall-clock jump
 * moves the minute deadline, never a stored one. */
static long long tick_deadline(long long last_tick, bool *minute)
{
	*minute = false;
	if (plat_screen_on() || apps_needs_seconds() || !plat_events_watched()) return last_tick + 1000;
	if (!plat_outer_on()) return -1;
	long long off = shell_outer_deadline();          /* the closed flip's outer display goes dark */
	long long minute_due = plat_now_ms() + plat_ms_to_next_minute();
	if (off >= 0 && off < minute_due) return off;
	*minute = true;
	return minute_due;
}

int main(void)
{
	/* Not dumpable: another process of the GUI's user (flip-ffmpeg parsing the person's media) cannot ptrace it or
	 * read its memory and hand over to flip-hookd as it (privileges.md, The GUI; this kernel has no Yama). Its forks
	 * keep this until they exec. */
	prctl(PR_SET_DUMPABLE, 0);
	plat_init();
	settings_sweep();
	shell_init();
	apps_start();
	first_boot_start();
	startup_sound();
	bt_receive_start();
	bt_handsfree_start();
	visual_voicemail_start();
	minimal_start();
	if (plat_exit_code < 0) {
		camera_recover();
		shell_key(K_LID, plat_lid_closed() ? 1 : 0);
	}
	long long last_tick = 0, last_minute = -1;       /* the first pass ticks, as before */
	while (plat_exit_code < 0) {
		plat_draw_lit();
		uint32_t next = lv_timer_handler();
		bool minute;
		long long due = tick_deadline(last_tick, &minute);
		long long now = plat_now_ms();
		int timeout = next == LV_NO_TIMER_READY || next > 3600000 ? -1 : (int)next;
		if (due >= 0 && (timeout < 0 || due - now < timeout)) timeout = due - now > 0 ? (int)(due - now) : 0;
		bool was_dark = !plat_screen_on();
		bool event = plat_poll(timeout);
		now = plat_now_ms();
		due = tick_deadline(last_tick, &minute);
		bool run = minute ? plat_wall_minute() != last_minute : due >= 0 && now >= due;
		if (run || (event && (was_dark || !plat_screen_on()))) {
			last_tick = now;
			last_minute = plat_wall_minute();
			shell_tick();
			apps_tick();
		}
	}
	lv_timer_handler();                  /* final frame (test screenshots) */
	shell_shutdown();                    /* stop media, preserve drafts/calls */
	plat_shutdown();
	return plat_exit_code;
}
