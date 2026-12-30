/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Host test of the recovery screen's charger readings: the kernel's report, the average current, stalls, and the time
 * to full, with made-up samples: 90 s per percent up to 82 %, then the top-off.
 * gcc -I../tools test-charge-view.c -o test-charge-view -lm && ./test-charge-view
 */
#define main vortex_recovery_main
#include "vortex-recovery-ui.c"
#undef main
#include <assert.h>
#include <sys/stat.h>

static struct charge_history h;
static struct charge_view v;
static int up;

static void start(const char *state)
{
	memset(&h, 0, sizeof(h));
	memset(&v, 0, sizeof(v));
	v.fresh = 1;
	strcpy(v.state, state);
	up = 200;
}

static void step(int pct, int path_ua, int ua)
{
	v.pct = pct;
	v.path_ua = path_ua;
	v.gauge_ua = -999000;	/* a reading taken in the charger's pause */
	v.car_uah += ua / 360;
	up += 10;
	charge_add(&h, &v, up, up * 1000LL);
}

static void charge(int from, int to, int topoff_min)
{
	start("charging");
	for (int t = 0; t <= (to - from) * 90; t += 10)
		step(from + t / 90, 450000, 400000);
	if (topoff_min)
		strcpy(v.state, "topping_off");
	for (int t = 0; t < topoff_min * 60; t += 10)
		step(to + t / 150, (int)(450000 * exp(-t / 2040.0)), 200000);
}

static void want(const char *what, int min, int max)
{
	printf("%s: %s: %d min\n", h.to_full_min >= min && h.to_full_min <= max ? "ok" : "FAIL", what, h.to_full_min);
	assert(h.to_full_min >= min && h.to_full_min <= max);
}

static void put(const char *dir, const char *name, const char *text)
{
	char path[160];
	FILE *f;

	snprintf(path, sizeof(path), "%s/%s", dir, name);
	f = fopen(path, "w");
	assert(f && fputs(text, f) >= 0 && !fclose(f));
}

int main(void)
{
	char dir[] = "/tmp/charge-view.XXXXXX", path[160];
	uint32_t color;

	charge(60, 61, 0);	want("too early to say", -1, -1);
	charge(50, 70, 0);	want("charging at 70 %", 67, 71);
	charge(80, 84, 0);	want("still charging above 82 %", 50, 52);
	charge(70, 82, 1);	want("top-off just begun", 48, 52);
	charge(70, 82, 20);	want("top-off, 20 minutes in", 29, 36);
	charge(70, 82, 60);	want("top-off about to end", 0, 2);
	start("topping_off");
	step(90, 250000, 200000); want("first sample in the top-off", 29, 32);

	/* The average comes from the charge counter; the gauge's reading stands in for the first sample only. */
	start("charging");
	step(50, 0, 400000);
	assert(h.avg_ma == -999);
	step(50, 0, 400000);
	assert(h.avg_ma == 399 || h.avg_ma == 400);

	/* A stall shows after one sample and is certain after two minutes; current, or no USB, ends it. */
	step(50, 0, -80000);
	assert(h.no_current == 1 && !strcmp(charge_label(&v, h.no_current, &color), "No current"));
	strcpy(v.state, "stalled");
	for (int i = 0; i < 11; i++)
		step(50, 0, -80000);
	assert(h.no_current == 12 && !strcmp(charge_label(&v, h.no_current, &color), "Not charging") && h.to_full_min == -1);
	strcpy(v.state, "charging");
	step(50, 0, 300000);
	assert(!h.no_current && !strcmp(charge_label(&v, 0, &color), "Charging"));
	strcpy(v.state, "no_usb");
	step(50, 0, -80000);
	strcpy(v.state, "charging");
	step(50, 0, -80000);	/* most of these ten seconds were without USB */
	assert(!h.no_current);

	/* Days in recovery: the level keeps the whole time, in order. */
	start("full");
	for (int i = 0; i < 3 * CHARGE_SAMPLES; i++)
		step(100 - i * 50 / (3 * CHARGE_SAMPLES), 0, -80000);
	assert(h.n > CHARGE_SAMPLES / 2 && h.n <= CHARGE_SAMPLES && h.level[0].up == 210 && h.level[0].pct == 100);
	assert(up - h.level[h.n - 1].up < 10 * h.every && h.level[h.n - 1].pct == 51);
	for (int i = 1; i < h.n; i++)
		assert(h.level[i].up > h.level[i - 1].up);

	/* The kernel's files. */
	assert(mkdtemp(dir));
	snprintf(path, sizeof(path), "%s/device", dir);
	assert(!mkdir(path, 0700));
	charge_dir = dir;
	charge_read(&v);
	assert(!v.fresh && !strcmp(charge_label(&v, 0, &color), "No data"));
	put(dir, "capacity", "22\n");
	put(dir, "device/soc_diag", "valid=1\nraw_soc_0p1pct=550\ncar_uah=-612243\n");
	charge_read(&v);
	assert(!v.fresh);
	put(dir, "device/charge_status", "state=charging\nkilled=0\nkill_stored=1\nkill_reason=none\nusb=1\nsource=computer\n"
	    "charger_on=1\nvbat_uv=3909429\ngauge_ua=306472\npath_ua=446428\ntemp_0p1c=-28\nvbus_uv=4877219\ncharge_sec=804\n"
	    "topoff_sec=7\npass_age_sec=0\ntemp_limit_0p1c=500\n");
	charge_read(&v);
	assert(v.fresh && v.pct == 22 && !v.killed && v.car_uah == -612243 && v.vbat_uv == 3909429 && v.gauge_ua == 306472 &&
	       v.path_ua == 446428 && v.temp_0p1c == -28 && v.usb_uv == 4877219 && v.charge_sec == 804 && !strcmp(v.source, "computer"));
	put(dir, "device/charge_status", "state=killed\nkilled=1\nkill_reason=overcurrent\nusb=0\nsource=none\npass_age_sec=46\n");
	charge_read(&v);
	assert(!v.fresh && v.killed && !strcmp(v.reason, "overcurrent") && !v.usb_uv);
	for (const char **p = (const char *[]){ "device/charge_status", "device/soc_diag", "capacity", "device", "", NULL }; *p; p++) {
		snprintf(path, sizeof(path), "%s/%s", dir, *p);
		assert(!remove(path));
	}
	puts("PASS: charge view");
	return 0;
}
