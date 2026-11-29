/* Per-SIM dial policy for the dialer: the carrier's ordinary two-digit numbers and its feature access codes,
 * exactly the two stock carrier-configuration lists that GsmMmiCode consults
 * (mmi_two_digit_number_pattern_string_array, feature_access_codes_string_array). Both are lists of exact
 * strings compared with String.equals, not patterns. Published once per SIM by the carrier setup next to
 * signal.conf; read here without an interpreter and without a JSON parser.
 *
 *     struct dial_policy policy;
 *     if (dial_policy_load(DIAL_POLICY_PATH, &policy) == 0) {
 *         context.two_digit_numbers = policy.two_digit;          // NULL-terminated, as mmi.h expects
 *         context.feature_access_codes = policy.feature_codes;
 *     } else { ... the policy is NOT known: do not treat this as "the carrier has no exceptions" ... }
 *
 * The file (private, replaced atomically, ASCII, at most DIAL_POLICY_FILE_MAX bytes):
 *     flip-dial-policy 1
 *     two <count>              0..DIAL_POLICY_TWO_MAX
 *     <entry>                  count lines: 1 or 2 characters of 0-9 * # +
 *     fac <count>              0..DIAL_POLICY_FAC_MAX
 *     <entry>                  count lines: 2 or 3 digits
 *     end
 * Every line ends with one line feed; nothing may follow "end". Two empty lists are a valid policy (the
 * framework default). Anything else is an error: a missing or unreadable file, a symbolic link, something that
 * is not a regular file, a wrong size, a NUL or any other byte outside the format, a count that does not match.
 * On error -1 is returned and both lists are left empty, so no part of a damaged file is ever used.
 *
 * No allocation: the strings live in the caller's struct. Not included: emergency numbers (the radio backend
 * answers that) and any carrier code list. */
#ifndef FLIP_DIAL_POLICY_H
#define FLIP_DIAL_POLICY_H

#define DIAL_POLICY_PATH "/run/flip/dial-policy"
#define DIAL_POLICY_TWO_MAX 32
#define DIAL_POLICY_FAC_MAX 16
#define DIAL_POLICY_FILE_MAX 256

struct dial_policy {
	const char *two_digit[DIAL_POLICY_TWO_MAX + 1];
	const char *feature_codes[DIAL_POLICY_FAC_MAX + 1];
	char text[DIAL_POLICY_FILE_MAX + 1];              /* the strings above point into this */
};

int dial_policy_load(const char *path, struct dial_policy *policy);   /* 0 = policy filled; -1 = not known */

#endif
