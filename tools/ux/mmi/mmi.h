/* What a dialled string is, exactly as the stock dialer decides it (GsmMmiCode.newFromDialString / processCode and
 * MtkGsmMmiCode's extra service codes, read from this phone's telephony-common; 3GPP TS 22.030):
 *   a call, a call with a one-off caller-ID choice (#31#number, *31#number), a supplementary-service code
 *   (*21*number#, *#43#, **04*old*new*new# ...), or a string to send to the network as USSD (*123#, a short code).
 * No code list of any operator is built in: whatever ends in # and is not a known service code goes to the
 * network, for every carrier. Pure function, no allocation, no I/O.
 *   struct mmi m; if (mmi_classify("*#21#", &context, &m) == 0) switch (m.kind) { ... }                          */
#ifndef FLIP_MMI_H
#define FLIP_MMI_H

#define MMI_DIAL_MAX 182          /* longest USSD string the radio adapter accepts; longer input is refused */
#define MMI_FIELD_MAX 48

enum mmi_kind { MMI_CALL, MMI_CALL_CLIR, MMI_SERVICE, MMI_USSD };
enum mmi_action { MMI_NO_ACTION, MMI_ACTIVATE /* * */, MMI_DEACTIVATE /* # */, MMI_INTERROGATE /* *# */,
                  MMI_REGISTER /* ** */, MMI_ERASE /* ## */ };

struct mmi {
	enum mmi_kind kind;
	enum mmi_action action;       /* MMI_SERVICE and MMI_CALL_CLIR */
	char code[4];                 /* service code, e.g. "21" */
	const char *service;          /* stock name of the code: "CFU", "WAIT", "CLIR", "PIN" ...; never NULL for MMI_SERVICE */
	char a[MMI_FIELD_MAX + 1], b[MMI_FIELD_MAX + 1], c[MMI_FIELD_MAX + 1], d[MMI_FIELD_MAX + 1];   /* SIA, SIB, SIC, password */
	char text[MMI_DIAL_MAX + 1];  /* MMI_CALL, MMI_CALL_CLIR: the number to dial; MMI_USSD: the string to send */
};

struct mmi_context {
	int in_call;                                          /* a call exists: one- and two-character strings are codes */
	int (*emergency)(const char *number, void *user);     /* local emergency number? NULL = none known */
	void *user;
	const char *const *two_digit_numbers;                 /* carrier's ordinary two-digit numbers, NULL-terminated, or NULL */
	const char *const *feature_access_codes;              /* carrier config feature_access_codes_string_array, or NULL */
};

/* 0 and *out filled; -1 for an empty string, one over MMI_DIAL_MAX or with a control character or a field over
 * MMI_FIELD_MAX: nothing may then be sent or dialled. context may be NULL (idle, no lists). */
int mmi_classify(const char *dial, const struct mmi_context *context, struct mmi *out);

#endif
