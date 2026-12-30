/* The Wi-Fi link's quality for the status bar, 0 to 3, from its signal in dBm (0: not known) and the quality shown
 * before (-1: none): the upper three steps of Android's WifiManager.calculateSignalLevel. A step is taken only once the
 * signal is 2 dB past its edge, so that a signal on the edge does not flicker. */
#ifndef FLIP_WIFI_QUALITY_H
#define FLIP_WIFI_QUALITY_H
static inline int wifi_quality_of(int dbm)
{
	int quality = dbm <= -100 ? 0 : (dbm + 100) * 4 / 45;
	return quality > 3 ? 3 : quality;
}
static inline int wifi_quality(int dbm, int before)
{
	if (!dbm) return 0;
	if (before < 0) return wifi_quality_of(dbm);
	int up = wifi_quality_of(dbm - 2), down = wifi_quality_of(dbm + 2);
	return up > before ? up : down < before ? down : before;
}
#endif
