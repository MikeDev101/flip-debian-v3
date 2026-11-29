/* Unit tests of the dial guard policy parser and decisions. Host only, synthetic numbers only.
 *   cc -std=c11 -D_DEFAULT_SOURCE -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror test_dial_guard.c dial_guard.c
 *   (run with TMPDIR set to a private directory; registerable as: c_suite dial-guard tools/telephony/dial-guard
 *    test_dial_guard.c dial_guard.c) */
#include "dial_guard.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int failures, checks;
#define CHECK(condition, ...) do { checks++; if (!(condition)) { failures++; \
	fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

static char directory[512], path[600];
static uid_t me;

static void write_policy(const char *text, size_t size, mode_t mode)
{
	unlink(path);
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
	if (fd < 0 || write(fd, text, size) != (ssize_t)size || fchmod(fd, mode)) { perror(path); exit(2); }
	close(fd);
}
static enum dial_guard_state load_text(const char *text, struct dial_guard *g)
{
	write_policy(text, strlen(text), 0644);
	return dial_guard_load(path, g, me);
}
static const char *const LISTED = "flip-dial-guard 1\ncall +15550100123\ncall 15550100124\nsms +15550100125\nend\n";

/* ------------------------------------------------------------------ parser */
static void test_parser(void)
{
	struct dial_guard g;
	unlink(path);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_ABSENT, "missing file is absent");
	char under_file[700]; snprintf(under_file, sizeof under_file, "%s/x", path);
	write_policy("x", 1, 0644);
	CHECK(dial_guard_load(under_file, &g, me) == DIAL_GUARD_INVALID, "ENOTDIR is not absent");

	CHECK(load_text("flip-dial-guard 1\nend\n", &g) == DIAL_GUARD_ARMED && !g.count[0] && !g.count[1], "empty list valid");
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED && g.count[DIAL_GUARD_CALL] == 2 && g.count[DIAL_GUARD_SMS] == 1 &&
	      !strcmp(g.number[DIAL_GUARD_CALL][0], "+15550100123") && !strcmp(g.number[DIAL_GUARD_SMS][0], "+15550100125"),
	      "entries stored exactly");
	CHECK(load_text("flip-dial-guard 1\nsms +15550100123\ncall +15550100123\nend\n", &g) == DIAL_GUARD_ARMED,
	      "same number in both kinds");
	CHECK(load_text("flip-dial-guard 1\ncall 1555010\ncall +15550100123456789012\nend\n", &g) == DIAL_GUARD_ARMED,
	      "7 and 20 digits are the bounds");

	static const char *const invalid[] = {
		"", "\n", "flip-dial-guard 1\n", "flip-dial-guard 1\nend", "flip-dial-guard 1\nend\n\n",
		"flip-dial-guard 1\nend\nx", "flip-dial-guard 1\r\nend\r\n", "flip-dial-guard 1\nend\r\n",
		"flip-dial-guard 2\nend\n", "flip-dial-guard\nend\n", " flip-dial-guard 1\nend\n", "FLIP-DIAL-GUARD 1\nend\n",
		"flip-dial-guard 1\ncall +15550100123\n", "flip-dial-guard 1\nEND\n", "flip-dial-guard 1\nend \n",
		"flip-dial-guard 1\n\nend\n", "flip-dial-guard 1\ncall  +15550100123\nend\n", "flip-dial-guard 1\ncall\t+15550100123\nend\n",
		"flip-dial-guard 1\nCALL +15550100123\nend\n", "flip-dial-guard 1\ndial +15550100123\nend\n",
		"flip-dial-guard 1\nussd *225#\nend\n", "flip-dial-guard 1\ncall +15550100123 \nend\n",
		"flip-dial-guard 1\ncall +155501\nend\n" /* 6 digits */, "flip-dial-guard 1\ncall 911\nend\n",
		"flip-dial-guard 1\ncall 112\nend\n", "flip-dial-guard 1\ncall +\nend\n", "flip-dial-guard 1\ncall ++15550100123\nend\n",
		"flip-dial-guard 1\ncall +1-555-010-0123\nend\n", "flip-dial-guard 1\ncall 1555 0100123\nend\n",
		"flip-dial-guard 1\ncall *15550100123\nend\n", "flip-dial-guard 1\ncall 15550100123#\nend\n",
		"flip-dial-guard 1\ncall 15550100123;\nend\n", "flip-dial-guard 1\ncall 15550100123,1\nend\n",
		"flip-dial-guard 1\ncall 15550100123p1\nend\n", "flip-dial-guard 1\ncall +155501001234567890123\nend\n",
		"flip-dial-guard 1\ncall 15550100123+\nend\n", "flip-dial-guard 1\ncall +15550100123\ncall +15550100123\nend\n",
		"flip-dial-guard 1\nsms +15550100123\nsms +15550100123\nend\n", "flip-dial-guard 1\nend\ncall +15550100123\nend\n",
		"flip-dial-guard 1\ncall +15550100123\nend\nend\n", "flip-dial-guard 1 \nend\n", "# comment\nflip-dial-guard 1\nend\n",
	};
	for (size_t i = 0; i < sizeof invalid / sizeof *invalid; i++) {
		CHECK(load_text(invalid[i], &g) == DIAL_GUARD_INVALID && !g.count[0] && !g.count[1], "invalid #%zu", i);
	}
	const char nul[] = "flip-dial-guard 1\ncall +15550100123\0\nend\n";
	write_policy(nul, sizeof nul - 1, 0644);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "NUL byte");

	/* 16 entries per kind accepted, the 17th is not; the list is never truncated silently */
	char text[4096]; size_t used = (size_t)snprintf(text, sizeof text, "flip-dial-guard 1\n");
	for (int i = 0; i < 16; i++) used += (size_t)snprintf(text + used, sizeof text - used, "call +155501001%02d\n", i);
	snprintf(text + used, sizeof text - used, "end\n");
	CHECK(load_text(text, &g) == DIAL_GUARD_ARMED && g.count[DIAL_GUARD_CALL] == 16, "16 entries");
	used += (size_t)snprintf(text + used, sizeof text - used, "call +15550100199\n");
	snprintf(text + used, sizeof text - used, "end\n");
	CHECK(load_text(text, &g) == DIAL_GUARD_INVALID, "17 entries");

	/* exactly DIAL_GUARD_FILE_MAX bytes is accepted (padding through the shape of a valid file is impossible,
	 * so check the size bound with an otherwise valid file of the maximum size built from long entries), more is not */
	used = (size_t)snprintf(text, sizeof text, "flip-dial-guard 1\n");
	for (int i = 0; i < 16; i++) used += (size_t)snprintf(text + used, sizeof text - used, "call +155501001%02d000000000\n", i);
	for (int i = 0; i < 16; i++) used += (size_t)snprintf(text + used, sizeof text - used, "sms +155501001%02d000000000\n", i);
	used += (size_t)snprintf(text + used, sizeof text - used, "end\n");
	CHECK(used < DIAL_GUARD_FILE_MAX && load_text(text, &g) == DIAL_GUARD_ARMED, "largest list fits (%zu bytes)", used);
	char big[DIAL_GUARD_FILE_MAX + 64]; memset(big, 'x', sizeof big);
	memcpy(big, "flip-dial-guard 1\nend\n", 22);
	write_policy(big, DIAL_GUARD_FILE_MAX + 1, 0644);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "over size");
	write_policy(big, sizeof big, 0644);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "well over size");

	/* file type, owner and mode */
	write_policy(LISTED, strlen(LISTED), 0644);
	char link[700]; snprintf(link, sizeof link, "%s/link", directory);
	unlink(link);
	if (symlink(path, link)) { perror("symlink"); exit(2); }
	CHECK(dial_guard_load(link, &g, me) == DIAL_GUARD_INVALID, "symbolic link to a valid file");
	unlink(link);
	if (symlink("/nonexistent-dial-guard-target", link)) { perror("symlink"); exit(2); }
	CHECK(dial_guard_load(link, &g, me) == DIAL_GUARD_INVALID, "dangling symbolic link is not absent");
	unlink(link);
	char sub[700]; snprintf(sub, sizeof sub, "%s/dir", directory);
	mkdir(sub, 0755);
	CHECK(dial_guard_load(sub, &g, me) == DIAL_GUARD_INVALID, "directory");
	rmdir(sub);
	char fifo[700]; snprintf(fifo, sizeof fifo, "%s/fifo", directory);
	unlink(fifo);
	if (mkfifo(fifo, 0644)) { perror("mkfifo"); exit(2); }
	alarm(5);                                       /* a blocking open would end the test here */
	CHECK(dial_guard_load(fifo, &g, me) == DIAL_GUARD_INVALID, "FIFO, without blocking");
	alarm(0);
	unlink(fifo);
	CHECK(dial_guard_load("/dev/null", &g, 0) == DIAL_GUARD_INVALID, "character device");
	write_policy(LISTED, strlen(LISTED), 0644);
	CHECK(dial_guard_load(path, &g, me + 1) == DIAL_GUARD_INVALID, "wrong owner");
	write_policy(LISTED, strlen(LISTED), 0664);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "group-writable");
	write_policy(LISTED, strlen(LISTED), 0646);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "other-writable");
	write_policy(LISTED, strlen(LISTED), 0400);
	CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_ARMED, "read-only is fine");
	if (me) {
		write_policy(LISTED, strlen(LISTED), 0000);
		CHECK(dial_guard_load(path, &g, me) == DIAL_GUARD_INVALID, "unreadable");
	} else printf("note: running as root, the unreadable-file case cannot be produced and was not checked\n");
}

/* ------------------------------------------------------------------ decisions */
static int lookups;
static const char *emergency_list[4];
static int emergency(const char *number, void *context)
{
	(void)context; lookups++;
	for (int i = 0; emergency_list[i]; i++) if (!strcmp(emergency_list[i], number)) return 1;
	return 0;
}

static enum dial_guard_reason at(const struct dial_guard *g, const char *command)
{
	return dial_guard_at(g, command, emergency, NULL);
}

/* SMS-SUBMIT TPDU the way flip-sms builds it, to a number ("+" or not) */
static void tpdu_for(const char *number, char *out, int first, int type_override)
{
	const char *digits = number[0] == '+' ? number + 1 : number;
	size_t n = strlen(digits), used = 0;
	int type = type_override ? type_override : number[0] == '+' ? 0x91 : 0x81;
	used += (size_t)sprintf(out + used, "%02X00%02X%02X", first, (unsigned)n, type);
	for (size_t i = 0; i < n; i += 2)
		used += (size_t)sprintf(out + used, "%c%c", i + 1 < n ? digits[i + 1] : 'F', digits[i]);
	sprintf(out + used, "0000" "05" "C8329BFD06");
}

static void test_calls(void)
{
	struct dial_guard g;
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED, "policy");
	CHECK(at(&g, "ATD+15550100123;") == DIAL_GUARD_PASS, "listed passes");
	CHECK(at(&g, "ATD15550100124;") == DIAL_GUARD_PASS, "listed without +");
	CHECK(at(&g, "ATD15550100123;") == DIAL_GUARD_NOT_LISTED, "no implicit '+' equivalence");
	CHECK(at(&g, "ATD+15550100124;") == DIAL_GUARD_NOT_LISTED, "no implicit '+' equivalence (other way)");
	CHECK(at(&g, "ATD5550100123;") == DIAL_GUARD_NOT_LISTED, "no national-form equivalence");
	CHECK(at(&g, "ATD+1555010012;") == DIAL_GUARD_NOT_LISTED, "a prefix of a listed number");
	CHECK(at(&g, "ATD+155501001234;") == DIAL_GUARD_NOT_LISTED, "a listed number as prefix");
	CHECK(at(&g, "ATD+15550100125;") == DIAL_GUARD_NOT_LISTED, "listed for texts only");
	CHECK(at(&g, "ATD+15550100999;") == DIAL_GUARD_NOT_LISTED, "unlisted");

	static const char *const universal[] = {"911", "112", "000", "08", "110", "118", "119", "999", "+911", "+112"};
	for (size_t i = 0; i < sizeof universal / sizeof *universal; i++) {
		char command[32]; snprintf(command, sizeof command, "ATD%s;", universal[i]);
		CHECK(at(&g, command) == DIAL_GUARD_EMERGENCY, "universal emergency %s", universal[i]);
	}
	/* an emergency number from the caller's sources wins over the list, with and without '+' */
	emergency_list[0] = "+15550100123"; emergency_list[1] = NULL;
	CHECK(at(&g, "ATD+15550100123;") == DIAL_GUARD_EMERGENCY, "listed but an emergency number");
	emergency_list[0] = "15550100123";
	CHECK(at(&g, "ATD+15550100123;") == DIAL_GUARD_EMERGENCY, "listed, emergency in national digits");
	emergency_list[0] = NULL;
	lookups = 0;
	at(&g, "ATD+15550100999;"); at(&g, "ATD911;"); at(&g, "ATD+15550100123,1;");
	CHECK(lookups == 0, "the emergency lookup runs only for a listed number (%d)", lookups);
	CHECK(at(&g, "ATD+15550100123;") == DIAL_GUARD_PASS && lookups > 0, "and it does run for a listed one");

	static const char *const smuggling[] = {
		"ATD+15550100123,1;", "ATD+15550100123,;", "ATD+15550100123p1;", "ATD+15550100123w1;", "ATD+15550100123;;",
		"ATD+15550100123;1", "ATD+15550100123", "ATD;", "ATD", "ATDT+15550100123;", "ATDP+15550100123;",
		"ATD+15550100123I;", "ATD+15550100123i;", "ATD+15550100123G;", "ATDL;", "ATDL", "ATD>1;", "ATD>SM1;",
		"ATD*31#+15550100123;", "ATD#31#+15550100123;", "ATD**21*+15550100123#;", "ATD+1 555 0100 123;",
		"ATD+1-555-0100-123;", "ATD(155)50100123;", "ATD+15550100123 ;", "ATD 911;", "ATD9-1-1;", "ATD+;",
		"ATD++15550100123;", "ATD1+5550100123;", "ATD+155501001231555010012315;", "ATD911,1;", "ATD112#;", "ATD*911;",
		"ATD#911;", "ATD+15550100123;\r", "ATD+15550100123;\nATD911;",
	};
	for (size_t i = 0; i < sizeof smuggling / sizeof *smuggling; i++)
		CHECK(at(&g, smuggling[i]) != DIAL_GUARD_PASS, "smuggling #%zu refused", i);
	CHECK(at(&g, "ATD+15550100123,1;") == DIAL_GUARD_MALFORMED, "post-dial is malformed, not judged on a prefix");
	CHECK(at(&g, "ATd+15550100123;") == DIAL_GUARD_RAW_COMMAND, "lower-case dial");
	CHECK(at(&g, "atd+15550100123;") == DIAL_GUARD_RAW_COMMAND, "lower-case command");
	CHECK(at(&g, "AT D+15550100123;") == DIAL_GUARD_RAW_COMMAND, "space before D");
	CHECK(at(&g, "ATE0D911;") == DIAL_GUARD_RAW_COMMAND, "dial chained behind a basic command");
	CHECK(at(&g, "A/") == DIAL_GUARD_RAW_COMMAND, "repeat last command line");
	CHECK(at(&g, "") == DIAL_GUARD_RAW_COMMAND && at(&g, NULL) == DIAL_GUARD_RAW_COMMAND, "empty");
}

static void test_raw(void)
{
	struct dial_guard g;
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED, "policy");
	static const char *const pass[] = {
		"AT", "ATA", "ATH", "ATE0Q0V1", "AT+CSQ", "AT+CLCC", "AT+CPIN?", "AT+CEREG?", "AT+COPS=?", "AT+COPS=0",
		"AT+COPS=1,2,\"31026\"", "AT+CFUN=1,1", "AT+CHLD=1", "AT+CMEE=1", "AT+CMER=1,0,0,2,0", "AT+EBOOT=0",
		"AT+ICCID=1", "AT+ESIMS=1", "AT+EIAREG=1", "AT+ECCAUSE=1", "AT+EDSBP=2", "AT+EGTYPE=1", "AT+EFUN=1",
		"AT+CMGF=0", "AT+CNMI=1,2,2,1,1", "AT+CSMS=1", "AT+CLIP=1", "AT+CRC=1", "AT+CEREG=3", "AT+CREG=2", "AT+ECSQ=1",
		"AT+EDALLOW=2,1", "AT+ECNCFG=1,0,,0", "AT+EIMSPDN=\"onoff\",1", "AT+EIMSPDN=\"confirm\",0,0",
		"AT+ECFGSET=\"mtk_ct_volte_support\",\"1\"", "AT+CIREG=2", "AT+CIREP=1", "AT+EIMSESS=1", "AT+EIMSCFG=1,0,0,0,1,1",
		"AT+EIMSVOLTE=1", "AT+EIMS=1", "AT+EAPNLOCK=1", "AT+EAPNSET", "AT+EAPNSET=\"ims\",1,\"\",\"\"",
		"AT+EAPNSET=\"ims\",2,\"type=ims;protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0\"",
		"AT+CGDCONT=1,\"IPV4V6\",\"example.test\"", "AT+CGDCONT?", "AT+EIAAPN=\"example.test\",0,\"IPV4V6\",\"IPV4V6\",0,\"\",\"\"",
		"AT+CRSM=176,28423,0,0,9", "AT+ERFIDX=1,-1", "AT+ESBP?", "AT+CEVDP?", "AT+CIMI", "AT+CGSN", "AT+CGATT=1",
	};
	for (size_t i = 0; i < sizeof pass / sizeof *pass; i++) CHECK(at(&g, pass[i]) == DIAL_GUARD_PASS, "safe %s", pass[i]);
	static const char *const refuse[] = {
		"AT+CSQ;D911", "AT+CSQ;+CDU=\"tel:911\"", "AT+CMEE=1;D911", "AT+CMEE=1 D911", "AT+CMEE=1D911", "AT+CSQ D911",
		"AT+CSQ?;D911", "AT+CPIN?D911", "AT+COPS=0;D+15550100123;", "AT+EAPNSET=\"ims\";D911", "AT+EAPNSET=\"ims",
		"AT+EAPNSET=\"a\\\";D911\"", "AT+EAPNSET=\"a\x01\"", "AT+cSQ", "AT+CSQX", "AT+CS", "AT+", "AT+CDU=\"tel:911\"",
		"AT+CDV=911", "AT+CUSD=1,\"*100#\",15", "AT+ECUSD=1,1,\"*100#\"", "AT+CMSS=1", "AT+CMGC=1", "AT+CMGW=1",
		"AT+CCFC=0,3,\"+15550100999\"", "AT+CTFR=\"+15550100999\"", "AT+CECALL=0", "AT+CSIM=10,\"A0C0000000\"",
		"AT+CLCK=\"AO\",1,\"0000\"", "AT+CPWD=\"SC\",\"0000\",\"1111\"", "AT+CHUP", "AT+CGDATA=1", "AT+EVTS=0,\"1\"",
		"AT+EDIAL=911", "AT+FLIPUSSD=*225#", "AT&F", "ATZ", "ATO", "ATH0", "ATA0", "ATS0=1", "ATE0", "AT+TESTCALLS=1:0",
		"AT+CHLD=1;D911",
	};
	for (size_t i = 0; i < sizeof refuse / sizeof *refuse; i++)
		CHECK(at(&g, refuse[i]) == DIAL_GUARD_RAW_COMMAND, "raw #%zu %s refused as raw (%s)", i, refuse[i],
		      dial_guard_reason_name(at(&g, refuse[i])));
}

static void test_sms(void)
{
	struct dial_guard g;
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED, "policy");
	char tpdu[256], command[400];
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	char *arguments[2] = {NULL, tpdu};
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_PASS, "listed text");
	snprintf(command, sizeof command, "AT+CMGS=%zu,\"00%s\"", strlen(tpdu) / 2, tpdu);
	CHECK(at(&g, command) == DIAL_GUARD_PASS, "listed text, inline form");
	tpdu_for("+15550100125", tpdu, 0x61, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_PASS, "multipart first octet");
	tpdu_for("+15550100123", tpdu, 0x21, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_NOT_LISTED, "listed for calls only");
	snprintf(command, sizeof command, "AT+CMGS=%zu,\"00%s\"", strlen(tpdu) / 2, tpdu);
	CHECK(at(&g, command) == DIAL_GUARD_NOT_LISTED, "inline, listed for calls only");
	tpdu_for("15550100125", tpdu, 0x21, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_NOT_LISTED, "national form");
	tpdu_for("911", tpdu, 0x21, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_EMERGENCY, "text to 911");
	tpdu_for("+15550100125", tpdu, 0x21, 0xD0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "alphanumeric address");
	tpdu_for("+15550100125", tpdu, 0x22, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "SMS-COMMAND");
	tpdu_for("+15550100125", tpdu, 0x20, 0);
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "deliver type");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[8 + 2 * 2] = 'F';                                  /* a filler in the middle: 'F' as a high nibble */
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "bad digit");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[8 + 2 * 5 + 1] = 'A';
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "digit A");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[8 + 2 * 5] = '0';                                  /* odd count must end with filler F */
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "missing filler");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[12] = 0;
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "truncated address");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[5] = '0';                                          /* digit count 0x0B -> 0x00 */
	tpdu[4] = '0';
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "zero digits");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	tpdu[3] = 'G';
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_MALFORMED, "not hex");
	tpdu_for("+15550100125", tpdu, 0x21, 0);
	char smsc[] = "07915155010099F9";
	char *with_centre[2] = {smsc, tpdu};
	CHECK(dial_guard_request(&g, 25, with_centre, sizeof with_centre, emergency, NULL) == DIAL_GUARD_MALFORMED, "own service centre");
	snprintf(command, sizeof command, "AT+CMGS=%zu,\"%s%s\"", strlen(tpdu) / 2, smsc, tpdu);
	CHECK(at(&g, command) == DIAL_GUARD_MALFORMED, "inline with a service centre");
	snprintf(command, sizeof command, "AT+CMGS=%zu,\"00%s\";D911", strlen(tpdu) / 2, tpdu);
	CHECK(at(&g, command) == DIAL_GUARD_MALFORMED, "inline with a chained dial");
	CHECK(at(&g, "AT+CMGS=12") == DIAL_GUARD_MALFORMED && at(&g, "AT+CMGS") == DIAL_GUARD_MALFORMED, "text-mode forms");
	CHECK(dial_guard_request(&g, 25, arguments, sizeof(char *), emergency, NULL) == DIAL_GUARD_MALFORMED, "short payload");
	emergency_list[0] = "+15550100125"; emergency_list[1] = NULL;
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_EMERGENCY, "text to an emergency number");
	emergency_list[0] = NULL;
}

struct ril_dial { const char *address; int clir; void *uus; };
static void test_requests(void)
{
	struct dial_guard g;
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED, "policy");
	struct ril_dial dial = {"+15550100123", 0, NULL};
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_PASS, "DIAL listed");
	dial.address = "+15550100999";
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_NOT_LISTED, "DIAL unlisted");
	dial.address = "911";
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_EMERGENCY, "DIAL 911");
	dial.address = "+15550100123,1";
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_MALFORMED, "DIAL post-dial");
	dial.address = "+15550100123"; dial.uus = &dial;
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_MALFORMED, "DIAL with UUS");
	CHECK(dial_guard_request(&g, 10, NULL, 0, emergency, NULL) == DIAL_GUARD_MALFORMED, "DIAL without payload");
	CHECK(dial_guard_request(&g, 151, NULL, 0, emergency, NULL) == DIAL_GUARD_EMERGENCY, "EMERGENCY_DIAL always");
	CHECK(dial_guard_request(&g, 29, "*225#", sizeof(char *), emergency, NULL) == DIAL_GUARD_SERVICE_CODE, "USSD");
	int decision = 0;
	CHECK(dial_guard_request(&g, 71, &decision, sizeof decision, emergency, NULL) == DIAL_GUARD_PASS, "toolkit decline");
	decision = 1;
	CHECK(dial_guard_request(&g, 71, &decision, sizeof decision, emergency, NULL) == DIAL_GUARD_TOOLKIT, "toolkit accept");
	decision = 0;
	CHECK(dial_guard_request(&g, 71, &decision, 2 * sizeof decision, emergency, NULL) == DIAL_GUARD_TOOLKIT, "toolkit odd size");
	CHECK(dial_guard_request(&g, 71, NULL, sizeof decision, emergency, NULL) == DIAL_GUARD_TOOLKIT, "toolkit no payload");
	char command[] = "ATD+15550100123;", prefix[] = "";
	char *strings[2] = {command, prefix};
	CHECK(dial_guard_request(&g, 60, strings, sizeof strings, emergency, NULL) == DIAL_GUARD_PASS, "raw listed dial");
	char other[] = "ATD911;"; strings[0] = other;
	CHECK(dial_guard_request(&g, 60, strings, sizeof strings, emergency, NULL) == DIAL_GUARD_EMERGENCY, "raw 911");
	CHECK(dial_guard_request(&g, 60, NULL, 0, emergency, NULL) == DIAL_GUARD_RAW_COMMAND, "raw without payload");
	strings[0] = NULL;
	CHECK(dial_guard_request(&g, 60, strings, sizeof strings, emergency, NULL) == DIAL_GUARD_RAW_COMMAND, "raw NULL command");
	/* request codes nobody classified: MTK IMS dial/emergency dial, conference dial, raw OEM bytes, other SMS
	 * sends, call forwarding/waiting/barring, toolkit envelopes, SS/USSD variants: refused while armed */
	static const int unknown[] = {0, -1, 4, 5, 7, 8, 9, 11, 26, 34, 36, 40, 59, 69, 84, 87, 107, 113, 150, 152, 2087,
				      2098, 2099, 2100, 2101, 2108, 2120, 2152, 52000, 65535};
	for (size_t i = 0; i < sizeof unknown / sizeof *unknown; i++)
		CHECK(dial_guard_request(&g, unknown[i], NULL, 0, emergency, NULL) == DIAL_GUARD_UNKNOWN_REQUEST, "code %d", unknown[i]);
	static const int safe[] = {1, 2, 3, 6, 12, 13, 14, 15, 16, 21, 23, 27, 30, 37, 41, 42, 43, 49, 50, 52, 57, 70, 72, 90,
				   91, 99, 102, 103, 111, 123, 128, 129, 138, 139, 2016, 2082, 2084, 2085, 11013, 53014, 53015, 57556};
	for (size_t i = 0; i < sizeof safe / sizeof *safe; i++)
		CHECK(dial_guard_request(&g, safe[i], NULL, 0, emergency, NULL) == DIAL_GUARD_PASS, "safe code %d", safe[i]);

	/* an unusable policy: every originating request refused as such, the non-originating ones still pass */
	CHECK(load_text("flip-dial-guard 1\ncall +15550100123\n", &g) == DIAL_GUARD_INVALID, "invalid policy");
	dial.address = "+15550100123"; dial.uus = NULL;
	CHECK(dial_guard_request(&g, 10, &dial, sizeof dial, emergency, NULL) == DIAL_GUARD_INVALID_POLICY, "invalid: DIAL");
	CHECK(dial_guard_request(&g, 151, NULL, 0, emergency, NULL) == DIAL_GUARD_INVALID_POLICY, "invalid: emergency");
	CHECK(dial_guard_request(&g, 29, "*225#", sizeof(char *), emergency, NULL) == DIAL_GUARD_INVALID_POLICY, "invalid: USSD");
	CHECK(dial_guard_request(&g, 2098, NULL, 0, emergency, NULL) == DIAL_GUARD_INVALID_POLICY, "invalid: unknown code");
	CHECK(at(&g, "ATD+15550100123;") == DIAL_GUARD_INVALID_POLICY, "invalid: raw dial");
	CHECK(at(&g, "AT+CUSD=1") == DIAL_GUARD_INVALID_POLICY, "invalid: raw command");
	char tpdu[256]; tpdu_for("+15550100123", tpdu, 0x21, 0);
	char *arguments[2] = {NULL, tpdu};
	CHECK(dial_guard_request(&g, 25, arguments, sizeof arguments, emergency, NULL) == DIAL_GUARD_INVALID_POLICY, "invalid: text");
	CHECK(at(&g, "ATH") == DIAL_GUARD_PASS && at(&g, "AT+CLCC") == DIAL_GUARD_PASS && at(&g, "AT+CHLD=1") == DIAL_GUARD_PASS,
	      "invalid: hang up and call list still work");
	decision = 0;
	CHECK(dial_guard_request(&g, 71, &decision, sizeof decision, emergency, NULL) == DIAL_GUARD_PASS, "invalid: decline still passes");
	for (size_t i = 0; i < sizeof safe / sizeof *safe; i++)
		CHECK(dial_guard_request(&g, safe[i], NULL, 0, emergency, NULL) == DIAL_GUARD_PASS, "invalid: safe code %d", safe[i]);

	for (int r = DIAL_GUARD_PASS; r <= DIAL_GUARD_UNKNOWN_REQUEST; r++) {
		const char *name = dial_guard_reason_name((enum dial_guard_reason)r);
		CHECK(strcspn(name, "0123456789") == strlen(name) && strcmp(name, "unknown"), "reason name %d", r);
	}
}

/* A frontend without a current emergency list (flip-modemd): armed, every call and text is refused, listed or not;
 * non-originating lines still pass; a fresh load never carries the flag over. */
static void test_no_emergency_list(void)
{
	struct dial_guard g;
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED && !g.no_emergency_list, "load starts without the legacy flag");
	CHECK(dial_guard_at(&g, "ATD+15550100123;", NULL, NULL) == DIAL_GUARD_PASS, "listed call passes on a list-holding path");
	g.no_emergency_list = 1;
	CHECK(dial_guard_at(&g, "ATD+15550100123;", NULL, NULL) == DIAL_GUARD_NO_EMERGENCY_LIST, "listed call refused without a list");
	CHECK(dial_guard_at(&g, "ATD911;", NULL, NULL) != DIAL_GUARD_PASS, "emergency still refused");
	CHECK(dial_guard_at(&g, "ATH", NULL, NULL) == DIAL_GUARD_PASS && dial_guard_at(&g, "AT+CLCC", NULL, NULL) == DIAL_GUARD_PASS,
	      "call control and status still pass");
	CHECK(!strcmp(dial_guard_reason_name(DIAL_GUARD_NO_EMERGENCY_LIST), "no-emergency-list"), "reason name");
	CHECK(load_text(LISTED, &g) == DIAL_GUARD_ARMED && !g.no_emergency_list, "a reload clears the flag");
}

int main(void)
{
	const char *temporary = getenv("TMPDIR");
	snprintf(directory, sizeof directory, "%s/dial-guard-unit-XXXXXX", temporary && *temporary ? temporary : "/tmp");
	if (!mkdtemp(directory)) { perror("mkdtemp"); return 2; }
	snprintf(path, sizeof path, "%s/dial-guard", directory);
	me = geteuid();
	test_parser();
	test_calls();
	test_raw();
	test_sms();
	test_requests();
	test_no_emergency_list();
	unlink(path); rmdir(directory);
	printf("%d/%d checks passed\n", checks - failures, checks);
	return failures != 0;
}
