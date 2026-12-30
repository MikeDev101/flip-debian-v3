/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Vortex V3 evdev -> uinput multi-tap T9 keypad service for native fbcon.
 *
 * Reuses the original Vortex V3 multi-tap layout (keypad-layout.h) without any
 * Wayland or terminal emulator dependencies. Supports dynamic bypass via
 * /run/vortex-keypad.bypass (ungrabs raw keypad for graphical applications).
 */
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#ifndef KEY_OK
#define KEY_OK 0x160
#endif

#define BYPASS_FLAG "/run/vortex-keypad.bypass"
#define MULTITAP_MS 650

enum typing_mode { MODE_LOWER = 0, MODE_UPPER = 1, MODE_DIGITS = 2, MODE_COUNT = 3 };

static volatile sig_atomic_t g_stop = 0;

static void on_sig(int sig) { (void)sig; g_stop = 1; }

static int64_t now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static const char *key_letters(unsigned int code)
{
	static const char *const digits[] = {
		" 0", "1.,?!:;'-\"/\\@#$%&*()+={}[]<>_~`^|",
		"abc2", "def3", "ghi4", "jkl5", "mno6", "pqrs7", "tuv8", "wxyz9"
	};
	if (code < KEY_1 || code > KEY_0)
		return NULL;
	return digits[code == KEY_0 ? 0 : 1 + code - KEY_1];
}

struct char_map { char ch; uint16_t code; int shift; };

static const struct char_map kmap[] = {
	{'a', KEY_A, 0}, {'b', KEY_B, 0}, {'c', KEY_C, 0}, {'d', KEY_D, 0},
	{'e', KEY_E, 0}, {'f', KEY_F, 0}, {'g', KEY_G, 0}, {'h', KEY_H, 0},
	{'i', KEY_I, 0}, {'j', KEY_J, 0}, {'k', KEY_K, 0}, {'l', KEY_L, 0},
	{'m', KEY_M, 0}, {'n', KEY_N, 0}, {'o', KEY_O, 0}, {'p', KEY_P, 0},
	{'q', KEY_Q, 0}, {'r', KEY_R, 0}, {'s', KEY_S, 0}, {'t', KEY_T, 0},
	{'u', KEY_U, 0}, {'v', KEY_V, 0}, {'w', KEY_W, 0}, {'x', KEY_X, 0},
	{'y', KEY_Y, 0}, {'z', KEY_Z, 0},
	{'0', KEY_0, 0}, {'1', KEY_1, 0}, {'2', KEY_2, 0}, {'3', KEY_3, 0},
	{'4', KEY_4, 0}, {'5', KEY_5, 0}, {'6', KEY_6, 0}, {'7', KEY_7, 0},
	{'8', KEY_8, 0}, {'9', KEY_9, 0}, {' ', KEY_SPACE, 0},
	{'-', KEY_MINUS, 0}, {'_', KEY_MINUS, 1}, {'=', KEY_EQUAL, 0}, {'+', KEY_EQUAL, 1},
	{'[', KEY_LEFTBRACE, 0}, {'{', KEY_LEFTBRACE, 1}, {']', KEY_RIGHTBRACE, 0}, {'}', KEY_RIGHTBRACE, 1},
	{'\\', KEY_BACKSLASH, 0}, {'|', KEY_BACKSLASH, 1}, {';', KEY_SEMICOLON, 0}, {':', KEY_SEMICOLON, 1},
	{'\'', KEY_APOSTROPHE, 0}, {'"', KEY_APOSTROPHE, 1}, {'`', KEY_GRAVE, 0}, {'~', KEY_GRAVE, 1},
	{',', KEY_COMMA, 0}, {'<', KEY_COMMA, 1}, {'.', KEY_DOT, 0}, {'>', KEY_DOT, 1},
	{'/', KEY_SLASH, 0}, {'?', KEY_SLASH, 1}, {'!', KEY_1, 1}, {'@', KEY_2, 1},
	{'#', KEY_3, 1}, {'$', KEY_4, 1}, {'%', KEY_5, 1}, {'^', KEY_6, 1},
	{'&', KEY_7, 1}, {'*', KEY_8, 1}, {'(', KEY_9, 1}, {')', KEY_0, 1},
};

static void emit(int ufd, uint16_t type, uint16_t code, int32_t val)
{
	struct input_event ev = { .type = type, .code = code, .value = val };
	(void)write(ufd, &ev, sizeof(ev));
}

static void tap_key(int ufd, uint16_t code, int shift)
{
	if (shift) emit(ufd, EV_KEY, KEY_LEFTSHIFT, 1);
	emit(ufd, EV_KEY, code, 1);
	emit(ufd, EV_SYN, SYN_REPORT, 0);
	emit(ufd, EV_KEY, code, 0);
	if (shift) emit(ufd, EV_KEY, KEY_LEFTSHIFT, 0);
	emit(ufd, EV_SYN, SYN_REPORT, 0);
}

static void emit_char(int ufd, char c, int upper)
{
	char lc = (char)tolower((unsigned char)c);
	for (size_t i = 0; i < sizeof(kmap) / sizeof(kmap[0]); i++) {
		if (kmap[i].ch == lc) {
			int sh = kmap[i].shift || (upper && isalpha((unsigned char)lc));
			tap_key(ufd, kmap[i].code, sh);
			return;
		}
	}
}

static int setup_uinput(void)
{
	struct uinput_setup us = { 0 };
	int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK);
	if (fd < 0)
		return -1;
	ioctl(fd, UI_SET_EVBIT, EV_KEY);
	for (int k = 1; k < 248; k++)
		ioctl(fd, UI_SET_KEYBIT, k);
	snprintf(us.name, sizeof(us.name), "Vortex V3 T9 Keypad");
	us.id.bustype = BUS_VIRTUAL;
	if (ioctl(fd, UI_DEV_SETUP, &us) < 0 || ioctl(fd, UI_DEV_CREATE) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

static int open_keypad(void)
{
	for (int i = 0; i < 8; i++) {
		char path[32], name[128] = { 0 };
		snprintf(path, sizeof(path), "/dev/input/event%d", i);
		int fd = open(path, O_RDONLY | O_NONBLOCK);
		if (fd < 0) continue;
		if (ioctl(fd, EVIOCGNAME(sizeof(name)), name) >= 0 &&
		    (strstr(name, "keypad") || strstr(name, "kpd") || strstr(name, "mt6739")))
			return fd;
		close(fd);
	}
	return -1;
}

int main(void)
{
	signal(SIGINT, on_sig);
	signal(SIGTERM, on_sig);

	int ufd = setup_uinput();
	int kfd = open_keypad();
	if (ufd < 0 || kfd < 0) {
		fprintf(stderr, "vortex-keypad-uinput: ufd=%d kfd=%d (%s)\n",
			ufd, kfd, strerror(errno));
		return 1;
	}

	int grabbed = 0;
	enum typing_mode mode = MODE_LOWER;
	unsigned int last_key = 0;
	size_t tap_idx = 0;
	int64_t last_ms = 0;

	while (!g_stop) {
		int want_grab = (access(BYPASS_FLAG, F_OK) != 0);
		if (want_grab != grabbed) {
			ioctl(kfd, EVIOCGRAB, want_grab ? 1 : 0);
			grabbed = want_grab;
			last_key = 0;
		}
		struct pollfd pfd = { .fd = kfd, .events = POLLIN };
		int r = poll(&pfd, 1, 250);
		if (r <= 0 || !grabbed)
			continue;
		struct input_event ev;
		while (read(kfd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
			if (ev.type != EV_KEY || ev.value != 1)
				continue;
			int64_t t = now_ms();
			if (ev.code == KEY_NUMERIC_POUND) {
				mode = (enum typing_mode)((mode + 1) % MODE_COUNT);
				last_key = 0;
				continue;
			}
			const char *letters = key_letters(ev.code);
			if (letters) {
				if (mode == MODE_DIGITS) {
					tap_key(ufd, (uint16_t)ev.code, 0);
					last_key = 0;
				} else if (ev.code == last_key && (t - last_ms) < MULTITAP_MS) {
					tap_idx = (tap_idx + 1) % strlen(letters);
					tap_key(ufd, KEY_BACKSPACE, 0);
					emit_char(ufd, letters[tap_idx], mode == MODE_UPPER);
					last_ms = t;
				} else {
					last_key = ev.code;
					tap_idx = 0;
					emit_char(ufd, letters[0], mode == MODE_UPPER);
					last_ms = t;
				}
				continue;
			}
			last_key = 0;
			if (ev.code == KEY_OK || ev.code == KEY_KPENTER)
				tap_key(ufd, KEY_ENTER, 0);
			else if (ev.code == KEY_BACK)
				tap_key(ufd, KEY_BACKSPACE, 0);
			else
				tap_key(ufd, (uint16_t)ev.code, 0);
		}
	}

	if (grabbed) ioctl(kfd, EVIOCGRAB, 0);
	ioctl(ufd, UI_DEV_DESTROY);
	close(kfd);
	close(ufd);
	return 0;
}
