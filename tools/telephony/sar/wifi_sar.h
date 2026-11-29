/* Wi-Fi SAR transmit-power backoff: the stock vendor sar_wifi.rc + iwpriv_system, natively (M1).
 *
 * Profiles (exact stock iwpriv_system argument lists for "wlan0 set_txpower"):
 *   WIFI_SAR_NORMAL     4 0       (wifi_default_power)
 *   WIFI_SAR_HEAD       2 0 37    (wifi_sar1: earpiece active, no cellular data activity)
 *   WIFI_SAR_HEAD_DATA  2 0 31    (wifi_sar0: earpiece active and cellular data moving)
 * Inputs, as the stock properties (meaning + stock producer):
 *   status    sys.rf.sar.status      1 Wi-Fi station, 3 hotspot, 4 no Wi-Fi SAR requirement (Wi-Fi off)
 *                                    — set by the stock Wi-Fi service
 *   earpiece  vendor.headset.wifi.sar 1 when the earpiece (receiver) is the active voice output — set by the
 *                                    stock audio HAL (audio.primary.mt6739.so); boot value 0
 *   datalink  sys.rf.sar.datalink    1 when cellular data activity is IN/OUT/INOUT, 0 when NONE/DORMANT; only
 *                                    updated while Wi-Fi is connected or hotspot is on — stock DcTracker
 *                                    updateDataActivity (polled counters). Boot value 0.
 * The actuator is the wireless-tools iwpriv algorithm: SIOCGIWPRIV → "set_txpower" (sub-ioctl 0x19 of the
 * unnamed real ioctl 0x8BEC on this driver, INT ×≤4, not fixed) → iwreq.u.data {pointer=ints, length=count,
 * flags=subcmd}. Resolved at run time from the driver's own table, so it follows any driver revision.
 */
#ifndef FLIP_WIFI_SAR_H
#define FLIP_WIFI_SAR_H

enum wifi_sar_profile { WIFI_SAR_NONE = -1, WIFI_SAR_NORMAL = 0, WIFI_SAR_HEAD = 1, WIFI_SAR_HEAD_DATA = 2 };

/* sar_wifi.rc triggers: only status 1/3 select a profile; anything else = NONE (do nothing). */
enum wifi_sar_profile wifi_sar_decide(int status, int earpiece, int datalink);
const char *wifi_sar_name(enum wifi_sar_profile p);
int wifi_sar_parse(const char *name); /* "normal"/"head"/"head-data" -> profile or -1 */

/* ioctl seam for tests; NULL = the real ioctl(2). */
typedef int (*wifi_sar_ioctl_fn)(int fd, unsigned long req, void *arg);
/* Apply on iface (e.g. "wlan0"). 0 ok; -1 errno set (ENODEV no such iface, EOPNOTSUPP no set_txpower). */
int wifi_sar_apply(const char *iface, enum wifi_sar_profile p, wifi_sar_ioctl_fn io);

#endif
