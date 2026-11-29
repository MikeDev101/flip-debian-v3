/* Low-battery warning rule, no LVGL (unit-tested on the host by tests/test_low_battery.c).
 * Levels are stock's: framework-res config_lowBatteryWarningLevel 15, config_criticalBatteryWarningLevel 5,
 * config_lowBatteryCloseWarningBump 5 (BatteryService closes the warning at 15 + 5). Stock SystemUI (PowerUI)
 * warns when the level falls into a lower bucket (<= 15, <= 5) unplugged, and clears on a charger or at >= 20. */
#ifndef LOW_BATTERY_H
#define LOW_BATTERY_H
#include <stdbool.h>
#include <string.h>

#define LOW_BATTERY_LEVEL 15
#define LOW_BATTERY_CRITICAL_LEVEL 5
#define LOW_BATTERY_CLOSE_LEVEL 20

enum low_battery_action { LOW_BATTERY_NOTHING, LOW_BATTERY_WARN, LOW_BATTERY_CLEAR };
struct low_battery { int warned; };     /* deepest level warned about since the last charger or recovery: 0, 1 low, 2 critical */

/* A confirmed charger clears even when the capacity is unreadable. */
static inline enum low_battery_action low_battery_step(struct low_battery *state, int level, const char *status)
{
	bool plugged = !strcmp(status, "Charging") || !strcmp(status, "Full") || !strcmp(status, "Not charging");
	if (!plugged && (level < 0 || level > 100 || strcmp(status, "Discharging"))) return LOW_BATTERY_NOTHING;
	if (plugged || level >= LOW_BATTERY_CLOSE_LEVEL) {
		bool warned = state->warned != 0;
		state->warned = 0;
		return warned ? LOW_BATTERY_CLEAR : LOW_BATTERY_NOTHING;
	}
	int depth = level <= LOW_BATTERY_CRITICAL_LEVEL ? 2 : level <= LOW_BATTERY_LEVEL ? 1 : 0;
	if (depth <= state->warned) return LOW_BATTERY_NOTHING;
	state->warned = depth;
	return LOW_BATTERY_WARN;
}
#endif
