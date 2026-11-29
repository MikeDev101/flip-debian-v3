/* Unit tests of the SNTP packet logic (sntp.c): cc -fsanitize=address,undefined test_sntp.c sntp.c && ./a.out */
#include "sntp.h"

#include <stdio.h>
#include <string.h>

static int failures;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

static void put(unsigned char *at, uint64_t value) { for (int i = 0; i < 8; i++) at[i] = (unsigned char)(value >> (56 - 8 * i)); }
static uint64_t stamp(int64_t unix_ms)             /* Unix milliseconds as an NTP timestamp */
{
	uint64_t seconds = (uint64_t)(unix_ms / 1000 + 2208988800LL) & 0xffffffffULL;
	return seconds << 32 | (uint64_t)(unix_ms % 1000) * 4294967296ULL / 1000;
}
/* A healthy server's answer to NONCE: it got the question at T2 and answered at T3. */
static void answer(unsigned char *packet, uint64_t nonce, int64_t t2, int64_t t3)
{
	memset(packet, 0, SNTP_PACKET);
	packet[0] = (4 << 3) | 4; packet[1] = 2;
	put(packet + 24, nonce); put(packet + 32, stamp(t2)); put(packet + 40, stamp(t3));
}

int main(void)
{
	unsigned char packet[SNTP_PACKET + 20];
	const uint64_t nonce = 0x0123456789abcdefULL;
	const int64_t now = 1795200000000LL;                 /* 2026-11-20 */
	int64_t offset = 0;

	sntp_request(packet, nonce);
	CHECK(packet[0] == 0x23);                            /* version 4, mode 3 */
	for (int i = 1; i < 40; i++) CHECK(packet[i] == 0);  /* nothing of this phone in it */
	CHECK(packet[40] == 0x01 && packet[47] == 0xef);

	/* the clock is 90 s slow; 40 ms each way, 10 ms in the server */
	answer(packet, nonce, now + 90000 + 40, now + 90000 + 50);
	CHECK(!sntp_reply(packet, SNTP_PACKET, nonce, now, now + 90, &offset) && offset == 90000);
	/* the clock is 3 days fast */
	answer(packet, nonce, now - 259200000LL + 20, now - 259200000LL + 21);
	CHECK(!sntp_reply(packet, SNTP_PACKET, nonce, now, now + 41, &offset) && offset == -259200000LL);
	/* the clock is right: an offset within the round trip */
	answer(packet, nonce, now + 30, now + 31);
	CHECK(!sntp_reply(packet, SNTP_PACKET, nonce, now, now + 61, &offset) && offset == 0);
	/* a longer packet (extensions) is read the same */
	answer(packet, nonce, now + 30, now + 31);
	CHECK(!sntp_reply(packet, sizeof packet, nonce, now, now + 61, &offset));
	/* the era that starts in 2036 */
	answer(packet, nonce, 2100000000000LL, 2100000000001LL);
	CHECK(!sntp_reply(packet, SNTP_PACKET, nonce, 2100000000000LL - 5000, 2100000000000LL - 4999, &offset) && offset == 5000);

	/* not believed */
	answer(packet, nonce, now, now + 1);
	CHECK(sntp_reply(packet, SNTP_PACKET - 1, nonce, now, now + 2, &offset) == -1);          /* short */
	CHECK(sntp_reply(NULL, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce + 1, now, now + 2, &offset) == -1);          /* not our question */
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now + 5, now, &offset) == -1);              /* received before sent */
	answer(packet, nonce, now, now + 1); packet[0] = (4 << 3) | 3;
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* a client's packet */
	answer(packet, nonce, now, now + 1); packet[0] = (4 << 3) | 5;
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* a broadcast */
	answer(packet, nonce, now, now + 1); packet[0] |= 0xc0;
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* unsynchronised */
	answer(packet, nonce, now, now + 1); packet[1] = 0;
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* kiss of death */
	answer(packet, nonce, now, now + 1); packet[1] = 16;
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);
	answer(packet, nonce, now, now + 1); memset(packet + 40, 0, 8);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* no transmit time */
	answer(packet, nonce, now, now + 1); memset(packet + 32, 0, 8);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* no receive time */
	answer(packet, nonce, now + 10, now);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* answered before it was asked */
	answer(packet, nonce, SNTP_FLOOR_MS - 2000, SNTP_FLOOR_MS - 1000);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* a server in the past */
	answer(packet, nonce, SNTP_FLOOR_MS, SNTP_FLOOR_MS);
	CHECK(!sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset));                   /* the floor itself */
	answer(packet, nonce, SNTP_CEILING_MS, SNTP_CEILING_MS);
	CHECK(sntp_reply(packet, SNTP_PACKET, nonce, now, now + 2, &offset) == -1);              /* past the horizon */

	if (!failures) puts("sntp: request, offsets, eras and every refused answer: OK");
	return failures != 0;
}
