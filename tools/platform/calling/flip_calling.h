/* HD Calling (Settings > Mobile network): what its options mean, in one place for the interface (settings.c), the
 * modem's plugin (mm-plugin-vortex.c) and, through vortex-calling-mode, the scripts.
 *
 * /etc/flip, each file one number:
 *   volte               Enable: calls over IMS at all (0 off, else on); read by its own users, not here
 *   calling_automatic   Automatic Connection: 1 on, 0 off
 *   calling_roaming     Roaming Preference, the index in its list: 0 WiFi while Roaming, 1 Cellular while Roaming
 *   calling_connection  Connection Preference, likewise: 0 WiFi Only, 1 Cellular Only; without Automatic Connection
 * One not written yet has the meaning of the settings before them, which are left as they are (an older interface put
 * back finds them): calling_preference (0 Automatic, 1 Cellular only, 2 Wi-Fi calling while roaming, 3 Wi-Fi calling
 * only), and before that wifi_calling (1: Automatic, else Cellular only). */
#ifndef FLIP_CALLING_H
#define FLIP_CALLING_H
#include "../settings/flip_read_setting.h"
#include <stdio.h>

enum { FLIP_CALLING_WIFI, FLIP_CALLING_CELLULAR };              /* the values of calling_roaming and calling_connection */
struct flip_calling { bool automatic; int roaming, connection; };

/* The modem's mode: 0 no Wi-Fi calling; else stock's AT+EWFCP values (MtkImsConfigImpl.setWfcMode) */
enum flip_calling_mode { FLIP_MODE_CELLULAR_ONLY, FLIP_MODE_WIFI_PREFERRED, FLIP_MODE_CELLULAR_PREFERRED, FLIP_MODE_WIFI_ONLY };

static inline int flip_calling_read(const char *etc, const char *name, int last, int otherwise)
{
    char path[512];
    if (snprintf(path, sizeof path, "%s/%s", etc, name) >= (int)sizeof path) return otherwise;
    int value = flip_read_setting_int(path, otherwise);
    return value >= 0 && value <= last ? value : otherwise;
}

static inline struct flip_calling flip_calling_load(const char *etc)
{
    int old = flip_calling_read(etc, "calling_preference", 3, -1);
    if (old < 0) old = flip_calling_read(etc, "wifi_calling", 1, 0) ? 0 : 1;
    return (struct flip_calling){
        .automatic = flip_calling_read(etc, "calling_automatic", 1, old == 0),
        .roaming = flip_calling_read(etc, "calling_roaming", 1, old == 1 ? FLIP_CALLING_CELLULAR : FLIP_CALLING_WIFI),
        .connection = flip_calling_read(etc, "calling_connection", 1, old == 3 ? FLIP_CALLING_WIFI : FLIP_CALLING_CELLULAR),
    };
}

/* While roaming, Roaming Preference decides whatever the others say; WiFi while Roaming is Wi-Fi preferred (the mobile
 * network when there is no Wi-Fi), or Wi-Fi alone where the phone uses nothing else at home either. At home, Automatic
 * Connection is cellular preferred with Wi-Fi allowed, else Connection Preference. */
static inline enum flip_calling_mode flip_calling_mode(struct flip_calling c, bool roaming)
{
    bool wifi_only = !c.automatic && c.connection == FLIP_CALLING_WIFI;
    if (roaming) return c.roaming == FLIP_CALLING_CELLULAR ? FLIP_MODE_CELLULAR_ONLY : wifi_only ? FLIP_MODE_WIFI_ONLY : FLIP_MODE_WIFI_PREFERRED;
    return c.automatic ? FLIP_MODE_CELLULAR_PREFERRED : wifi_only ? FLIP_MODE_WIFI_ONLY : FLIP_MODE_CELLULAR_ONLY;
}

/* The mode now: the files of ETC, and the plugin's roaming state in DEVICE (/run/flip-device) */
static inline enum flip_calling_mode flip_calling_mode_now(const char *etc, const char *device)
{
    return flip_calling_mode(flip_calling_load(etc), flip_calling_read(device, "roaming", 1, 0) == 1);
}

/* What the radio side says, for the status of the HD Calling row. NOW and the deadlines in CLOCK_BOOTTIME seconds. */
struct flip_calling_facts {
    bool enabled, airplane, wifi;           /* Enable; airplane mode; a Wi-Fi network connected */
    bool registered, over_wifi;             /* volte: IMS registered for calls; vowifi: over Wi-Fi */
    bool refused, wifi_refused;             /* volte-problem; wifi-calling-problem */
    bool changed;                           /* an option changed a moment ago: the radio side has not taken it up yet */
    long long now, activating, switching, handover;    /* volte-activating, calling-switching, calling-handover */
    enum flip_calling_mode mode;
};
static inline const char *flip_calling_status(const struct flip_calling_facts *f)
{
    enum { NOWHERE, CELLULAR, WIFI, EITHER } target =
        f->mode == FLIP_MODE_WIFI_ONLY || f->mode == FLIP_MODE_WIFI_PREFERRED ?
            (f->wifi ? WIFI : f->mode == FLIP_MODE_WIFI_PREFERRED && !f->airplane ? CELLULAR : NOWHERE) :
        !f->airplane ? (f->wifi && f->mode == FLIP_MODE_CELLULAR_PREFERRED ? EITHER : CELLULAR) :
        f->wifi && f->mode == FLIP_MODE_CELLULAR_PREFERRED ? WIFI : NOWHERE;
    bool there = f->registered && (target == EITHER || target == (f->over_wifi ? WIFI : CELLULAR));

    if (!f->enabled) return "Off";
    if (f->registered && f->now < f->handover) return "Switching";
    if (there) return "On";
    if (f->changed) return f->registered ? "Switching" : "Connecting";
    if (f->refused || (f->wifi_refused && target == WIFI)) return f->registered && f->mode != FLIP_MODE_WIFI_ONLY ? "On" : "Problem";
    if (target != NOWHERE && f->now < f->switching) return "Switching";
    if (f->registered) return "On";
    return target != NOWHERE && f->now < f->activating ? "Connecting" : "Problem";
}
#endif
