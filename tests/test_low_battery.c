/* Host unit tests of the low-battery rule (build/gui/low_battery.h), run by tools/test-all.sh (c_suite
 * low-battery). Exit 0 when every case passes; the failing cases are printed. */
#include "low_battery.h"
#include <stdio.h>

#define N LOW_BATTERY_NOTHING
#define W LOW_BATTERY_WARN
#define C LOW_BATTERY_CLEAR
#define D "Discharging"
#define P "Charging"

struct reading { int level; const char *status; enum low_battery_action expected; };
struct sequence { const char *name; struct reading steps[16]; };

static const struct sequence cases[] = {
	{"healthy readings do nothing", {{87, D, N}, {50, D, N}, {21, D, N}, {20, D, N}, {16, D, N}, {-2}}},
	{"16 to 15 warns once, repeated 15 does not", {{16, D, N}, {15, D, W}, {15, D, N}, {15, D, N}, {14, D, N}, {6, D, N}, {-2}}},
	{"6 to 5 warns again (critical), then nothing to 0", {{16, D, N}, {15, D, W}, {6, D, N}, {5, D, W}, {5, D, N}, {4, D, N}, {1, D, N}, {0, D, N}, {-2}}},
	{"boot already low warns at the first reading", {{12, D, W}, {12, D, N}, {11, D, N}, {-2}}},
	{"boot already critical warns once, not twice", {{3, D, W}, {3, D, N}, {2, D, N}, {-2}}},
	{"boot low while charging: nothing; unplugged: warns", {{12, P, N}, {12, P, N}, {12, D, W}, {12, D, N}, {-2}}},
	{"jump from healthy to critical warns once", {{40, D, N}, {4, D, W}, {4, D, N}, {3, D, N}, {-2}}},
	{"jump from healthy to low then critical: two warnings", {{40, D, N}, {10, D, W}, {2, D, W}, {-2}}},
	{"hysteresis: back to 16-19 and down again does not warn", {{15, D, W}, {16, D, N}, {19, D, N}, {15, D, N}, {14, D, N}, {-2}}},
	{"recovery to 20 clears and re-arms", {{15, D, W}, {20, D, C}, {20, D, N}, {15, D, W}, {-2}}},
	{"charger clears; unplugged still low warns again", {{15, D, W}, {15, P, C}, {16, P, N}, {16, D, N}, {15, D, W}, {-2}}},
	{"charger at 10 then unplugged at 10 warns again (stock)", {{10, D, W}, {10, P, C}, {10, D, W}, {-2}}},
	{"recharge and second drop warn again", {{15, D, W}, {5, D, W}, {5, P, C}, {60, P, N}, {60, D, N}, {15, D, W}, {5, D, W}, {-2}}},
	{"never while charging, at any level", {{15, P, N}, {5, P, N}, {1, P, N}, {0, P, N}, {-2}}},
	{"Full and Not charging count as plugged", {{15, D, W}, {15, "Full", C}, {14, "Not charging", N}, {14, D, W}, {-2}}},
	{"Not charging clears like a charger", {{15, D, W}, {15, "Not charging", C}, {15, D, W}, {-2}}},
	{"unreadable level while unplugged retains state", {{-1, D, N}, {15, D, W}, {-1, D, N}, {15, D, N}, {-2}}},
	{"confirmed charger clears even with unreadable capacity", {{15, D, W}, {-1, P, C}, {-1, P, N}, {15, D, W}, {-2}}},
	{"out-of-range level retains state", {{101, D, N}, {15, D, W}, {150, D, N}, {14, D, N}, {150, P, C}, {14, D, W}, {-2}}},
	{"unknown or empty status changes nothing", {{15, "Unknown", N}, {15, "", N}, {15, D, W}, {15, "Unknown", N}, {16, "", N}, {14, D, N}, {-2}}},
	{"clear only once", {{15, D, W}, {25, D, C}, {30, D, N}, {30, P, N}, {-2}}},
	{"edges: 15 low, 5 critical, 19 not cleared, 20 cleared", {{19, D, N}, {15, D, W}, {19, D, N}, {6, D, N}, {5, D, W}, {19, D, N}, {20, D, C}, {-2}}},
};

int main(void)
{
	unsigned failed = 0, checked = 0;
	for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
		struct low_battery state = {0};
		for (unsigned s = 0; cases[i].steps[s].level != -2; s++) {
			const struct reading *r = &cases[i].steps[s];
			enum low_battery_action got = low_battery_step(&state, r->level, r->status);
			checked++;
			if (got != r->expected) {
				failed++;
				printf("FAIL %s: step %u (%d, \"%s\") gave %d, expected %d\n", cases[i].name, s + 1, r->level, r->status, got, r->expected);
				break;
			}
		}
	}
	printf("%u cases, %u readings checked, %u failed\n", (unsigned)(sizeof cases / sizeof cases[0]), checked, failed);
	return failed != 0;
}
