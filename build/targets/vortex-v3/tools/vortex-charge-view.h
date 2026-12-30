/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * What the charger is doing, for every screen that shows it: the kernel's charge_status in words, the average current
 * from the charge counter, the level since the start, and the time to full. Reads only.
 */
#ifndef _VORTEX_CHARGE_VIEW_H_
#define _VORTEX_CHARGE_VIEW_H_

#include <math.h>

#define CHARGE_SAMPLE_SEC 10
#define CHARGE_SAMPLES 4096
/*
 * Top-off, measured on this phone on December 16, 2026: it starts at 82 %, the charger current then falls by a factor of
 * e in 34 minutes, and the charge ends at about 100 mA (the kernel wants six readings in a row at or below 120 mA).
 */
#define TOPOFF_PCT 82
#define TOPOFF_TAU_MIN 34.0
#define FULL_MA 100.0
#define START_MA 450.0

static const char *charge_dir = "/sys/class/power_supply/battery";

struct charge_view {
	char state[24], source[16], reason[32];
	int fresh, killed, pct, gauge_ua, path_ua, vbat_uv, usb_uv, temp_0p1c, charge_sec;
	long long car_uah;
};

struct charge_history {
	int avg_ma;		/* into the battery, over the last two samples; the gauge's reading for the first */
	int no_current;		/* samples in a row with the charger on and nothing reaching the battery */
	int to_full_min;	/* -1: not known */
	int n, every, skipped;
	struct { int up, pct; } level[CHARGE_SAMPLES];
	int seen, was_filling;
	long long car_uah, at_ms;
	int c0, t0, c1, t1, last;	/* whole steps of one uninterrupted charge */
	double taper;
};

static const struct charge_view *g_sim_charge;	/* for captures without a phone */

static int charge_is(const struct charge_view *v, const char *state)
{
	return !strcmp(v->state, state);
}

static void charge_read(struct charge_view *v)
{
	char path[128], line[96], val[48];
	int car = 0, usb = 0, age = 0;
	FILE *f;

	if (g_sim_charge) {
		*v = *g_sim_charge;
		return;
	}
	memset(v, 0, sizeof(*v));
	snprintf(path, sizeof(path), "%s/capacity", charge_dir);
	if (read_sysfs_int(path, &v->pct) < 0 || v->pct < 0 || v->pct > 100)
		return;
	snprintf(path, sizeof(path), "%s/device/soc_diag", charge_dir);
	f = fopen(path, "r");
	while (f && fgets(line, sizeof(line), f))
		car |= sscanf(line, "car_uah=%lld", &v->car_uah) == 1;
	if (f)
		fclose(f);
	snprintf(path, sizeof(path), "%s/device/charge_status", charge_dir);
	f = fopen(path, "r");
	if (!f)
		return;
	while (fgets(line, sizeof(line), f)) {
		const struct { const char *key; int *out; } ints[] = {
			{ "killed", &v->killed }, { "usb", &usb }, { "gauge_ua", &v->gauge_ua }, { "path_ua", &v->path_ua },
			{ "vbat_uv", &v->vbat_uv }, { "vbus_uv", &v->usb_uv }, { "temp_0p1c", &v->temp_0p1c },
			{ "charge_sec", &v->charge_sec }, { "pass_age_sec", &age },
		};
		char *eq = strchr(line, '=');

		if (!eq || sscanf(eq + 1, "%47s", val) != 1)
			continue;
		*eq = '\0';
		if (!strcmp(line, "state"))
			snprintf(v->state, sizeof(v->state), "%.23s", val);
		else if (!strcmp(line, "source"))
			snprintf(v->source, sizeof(v->source), "%.15s", val);
		else if (!strcmp(line, "kill_reason"))
			snprintf(v->reason, sizeof(v->reason), "%.31s", val);
		for (size_t i = 0; i < sizeof(ints) / sizeof(ints[0]); i++)
			if (!strcmp(line, ints[i].key))
				*ints[i].out = atoi(val);
	}
	fclose(f);
	if (!usb)
		v->usb_uv = 0;
	/* The kernel looks at the charger at least every few seconds; older than this, the numbers say nothing. */
	v->fresh = car && v->state[0] && v->source[0] && age <= 45;
}

/* One sample, every CHARGE_SAMPLE_SEC. @up: seconds since boot, @ms: the same clock for the average. */
static void charge_add(struct charge_history *h, const struct charge_view *v, int up, long long ms)
{
	int filling = charge_is(v, "charging") || charge_is(v, "stalled"), topping = charge_is(v, "topping_off");
	long long moved = v->car_uah - h->car_uah;
	int known = h->seen && ms > h->at_ms;

	if (!v->fresh)
		return;
	/*
	 * The charger pauses a second in ten to measure the battery, so momentary readings can hit the pause every time and
	 * look like no current. The charge counter misses nothing.
	 */
	h->avg_ma = known ? (int)(moved * 3600 / (ms - h->at_ms)) : v->gauge_ua / 1000;
	if (!filling || (known && moved > 0))
		h->no_current = 0;
	else if (known && h->was_filling)	/* the first average after plugging in includes the time without USB */
		h->no_current++;
	h->seen = 1;
	h->was_filling = filling;
	h->car_uah = v->car_uah;
	h->at_ms = ms;

	h->to_full_min = -1;
	if (up < 120)	/* the gauge settles for two minutes after a boot */
		return;
	if (!h->every)
		h->every = 1;
	if (h->n == CHARGE_SAMPLES) {	/* half the detail, twice the time */
		h->n /= 2;
		h->every *= 2;
		for (int i = 0; i < h->n; i++)
			h->level[i] = h->level[i * 2];
	}
	if (!h->n || ++h->skipped >= h->every) {
		h->level[h->n].up = up;
		h->level[h->n++].pct = v->pct;
		h->skipped = 0;
	}

	/* Single readings of the charger current are noisy: smooth over five minutes. */
	if (!topping)
		h->taper = START_MA;
	else if (!h->taper)
		h->taper = v->path_ua / 1000.0;
	else
		h->taper += (v->path_ua / 1000.0 - h->taper) / 30;
	if (!charge_is(v, "charging")) {
		h->c0 = h->last = -1;
	} else {
		if (h->n == 1)
			h->c0 = h->last = -1;
		if (h->last >= 0 && v->pct != h->last) {
			if (h->c0 < 0) {
				h->c0 = v->pct;
				h->t0 = up;
			}
			h->c1 = v->pct;
			h->t1 = up;
		}
		h->last = v->pct;
	}
	if (topping)
		h->to_full_min = h->taper > FULL_MA ? (int)(TOPOFF_TAU_MIN * log(h->taper / FULL_MA)) : 0;
	else if (h->last >= 0 && h->c0 >= 0 && h->c1 >= h->c0 + 3)
		h->to_full_min = (int)(TOPOFF_TAU_MIN * log(START_MA / FULL_MA)) + (v->pct < TOPOFF_PCT ?
			(int)((long long)(TOPOFF_PCT - v->pct) * (h->t1 - h->t0) / (h->c1 - h->c0) / 60) : 0);
}

static const char *charge_label(const struct charge_view *v, int no_current, uint32_t *color)
{
	static const struct { const char *state, *label; uint32_t color; } labels[] = {
		{ "charging", "Charging", 0x3fb950 }, { "stalled", "Not charging", 0xf85149 },
		{ "topping_off", "Topping off", 0x3fb950 }, { "full", "Full", 0x3fb950 },
		{ "no_usb", "On battery", 0x94a3b8 }, { "usb_not_ready", "Waiting for USB", 0xd29922 },
		{ "weak_supply", "Weak supply", 0xd29922 }, { "boot_wait", "Starting", 0xd29922 }, { "off", "Paused", 0xd29922 },
		{ "too_cold", "Too cold", 0xd29922 }, { "too_hot", "Too hot", 0xf85149 }, { "fault_pause", "Paused, fault", 0xf85149 },
		{ "sensor_error", "Sensor error", 0xf85149 }, { "killed", "Stopped", 0xf85149 },
	};

	*color = 0xd29922;
	if (!v->fresh)
		return "No data";
	/* The kernel's "charging" means that the charger is switched on. Say what reaches the battery. */
	if (no_current) {
		if (no_current >= 12)
			*color = 0xf85149;
		return no_current >= 12 ? "Not charging" : "No current";
	}
	for (size_t i = 0; i < sizeof(labels) / sizeof(labels[0]); i++)
		if (charge_is(v, labels[i].state)) {
			*color = labels[i].color;
			return labels[i].label;
		}
	return v->state;
}

#endif /* _VORTEX_CHARGE_VIEW_H_ */
