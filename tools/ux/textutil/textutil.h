/* Messaging text helpers. C99, no allocation.
 *
 * sms_count(): what the network will charge for a text, exactly as 3GPP 23.038/23.040 encode it (and AOSP's
 *   SmsMessage.calculateLength without national language shift tables): GSM 7-bit default alphabet
 *   (extension chars ^{}\[~]|€ cost 2 septets) 160 single / 153 per part; otherwise UCS-2 70 / 67 per part,
 *   counting UTF-16 code units (emoji = 2).
 *   Composer: show "<remaining>/<segments>" only when remaining < 20 or segments > 1; switch to MMS when
 *   segments > carrier smsToMmsTextThreshold (stock carrier config; -1 = never).
 * otp_find(): verification code in an incoming SMS for the big display. Conservative: needs a keyword
 *   (code, OTP, passcode, PIN, verification, verify, one-time, security code, código, קוד, код) and a 4–8 digit
 *   token (optionally split once by '-' or ' ', e.g. "123-456", or prefixed "G-") that is not part of a longer
 *   number, a phone number, an amount ($12.34) or a date/time. Returns length written (digits only) or 0.
 */
#ifndef FLIP_TEXTUTIL_H
#define FLIP_TEXTUTIL_H
#include <stddef.h>

typedef struct {
	int segments;     /* 1.. */
	int units;        /* septets (gsm7) or UTF-16 code units (ucs2) used */
	int remaining;    /* units left in the current segment */
	int ucs2;         /* 1 when the text needs UCS-2 */
} sms_len;

void sms_count(const char *utf8, sms_len *out);
int sms_should_be_mms(const sms_len *l, int carrier_threshold);
size_t otp_find(const char *utf8, char *code, size_t cap);
#endif
