#include "sntp.h"

#include <string.h>

void sntp_request(unsigned char packet[SNTP_PACKET], uint64_t nonce)
{
	memset(packet, 0, SNTP_PACKET);
	packet[0] = (4 << 3) | 3;                         /* leap 0, version 4, mode 3 (client) */
	for (int i = 0; i < 8; i++) packet[40 + i] = (unsigned char)(nonce >> (56 - 8 * i));
}

static uint64_t field(const unsigned char *at)
{
	uint64_t value = 0;
	for (int i = 0; i < 8; i++) value = value << 8 | at[i];
	return value;
}

/* An NTP timestamp (seconds since 1900 and a binary fraction) as Unix milliseconds. Seconds below 2^31 belong to
 * the era that starts in 2036 (RFC 4330, 3.). */
static int64_t unix_ms(uint64_t stamp)
{
	int64_t seconds = (int64_t)(stamp >> 32);
	if (seconds < 0x80000000LL) seconds += 0x100000000LL;
	return (seconds - 2208988800LL) * 1000 + (int64_t)(((stamp & 0xffffffffULL) * 1000 + 0x80000000ULL) >> 32);   /* to the nearest ms */
}

int sntp_reply(const unsigned char *packet, size_t size, uint64_t nonce, int64_t t1_ms, int64_t t4_ms, int64_t *offset_ms)
{
	if (!packet || size < SNTP_PACKET || t4_ms < t1_ms) return -1;
	int leap = packet[0] >> 6, mode = packet[0] & 7, stratum = packet[1];
	if (mode != 4 || leap == 3 || stratum == 0 || stratum > 15) return -1;
	if (field(packet + 24) != nonce) return -1;       /* originate: our transmit timestamp given back */
	uint64_t received = field(packet + 32), sent = field(packet + 40);
	if (!sent || !received) return -1;
	int64_t t2 = unix_ms(received), t3 = unix_ms(sent);
	if (t3 < t2 || t3 < SNTP_FLOOR_MS || t3 >= SNTP_CEILING_MS) return -1;
	*offset_ms = ((t2 - t1_ms) + (t3 - t4_ms)) / 2;
	return 0;
}
