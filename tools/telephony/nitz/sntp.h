/* Network time over Wi-Fi: one SNTP exchange (RFC 4330), the second source of "Automatic date & time".
 * Stock Android: NtpTrustedTime asks the configured server (pool.ntp.org on this phone's build: Settings
 * NTPPreferenceController's default) when a network comes up, and the time detector uses that time only while
 * telephony has given none (config_autoTimeSourcesPriority: telephony, then network).
 * Pure functions: no sockets, no clocks. Times are milliseconds since the Unix epoch. */
#ifndef FLIP_SNTP_H
#define FLIP_SNTP_H
#include <stddef.h>
#include <stdint.h>

#define SNTP_PACKET 48
#define SNTP_PORT 123
/* The earliest time a server is believed: 2024-01-01 (this software did not exist before). A reply before it, or
 * past the 32-bit horizon, is a broken or hostile server. */
#define SNTP_FLOOR_MS (1704067200LL * 1000)
#define SNTP_CEILING_MS (2145916800LL * 1000)          /* 2038-01-01 */

/* A client request: version 4, mode 3, and NONCE as its transmit timestamp. The clock is not sent: a random
 * number the server must give back identifies our question and tells an observer nothing. */
void sntp_request(unsigned char packet[SNTP_PACKET], uint64_t nonce);

/* The server's answer to that request, received at T4_MS and sent at T1_MS by the local clock.
 * 0 = accepted, *offset_ms = server time minus local time. -1 = not an answer to believe: too short, not from a
 * server (mode 4), not our question (the nonce), unsynchronised (leap 3), a kiss-of-death or bad stratum (0 or
 * above 15), no transmit time, or a time outside SNTP_FLOOR_MS..SNTP_CEILING_MS. */
int sntp_reply(const unsigned char *packet, size_t size, uint64_t nonce, int64_t t1_ms, int64_t t4_ms, int64_t *offset_ms);
#endif
