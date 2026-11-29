/* make -C tools/telephony/stk test  (vectors modelled on 3GPP TS 31.124 / ETSI TS 102 384) */
#define _POSIX_C_SOURCE 200809L
#include "cat.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)
#define EQ(a, b) do { checks++; if (strcmp((a), (b))) { fails++; fprintf(stderr, "%s:%d:\n  got %s\n want %s\n", __FILE__, __LINE__, (a), (b)); } } while (0)

static cat_cmd c;
static char hex[1300];

static void display_text(void)
{
	CHECK(cat_parse("D01A8103012180820281028D0F04546F6F6C6B697420546573742031", &c) == 0);
	CHECK(c.number == 1 && c.type == CAT_DISPLAY_TEXT && c.qualifier == 0x80 && c.dest_device == 0x02);
	EQ(c.text, "Toolkit Test 1");
	CHECK(cat_policy(&c) == CAT_ACT_UI_DISPLAY);
	CHECK(cat_terminal_response(&c, CAT_OK, hex, sizeof hex) > 0);
	EQ(hex, "810301218082028281830100");
	CHECK(cat_terminal_response_unable(&c, 0x01, hex, sizeof hex) > 0);
	EQ(hex, "81030121808202828183022001");
	CHECK(cat_terminal_response_unable(&c, 0x01, hex, 8) == -1);
	/* UCS2 Cyrillic */
	CHECK(cat_parse("D0248103012100820281028D190804170414042004100412042104220412042304190422041" "5", &c) == 0);
	EQ(c.text, "ЗДРАВСТВУЙТЕ");
}

static void set_up_menu_and_selection(void)
{
	CHECK(cat_parse("D03B810301250082028182850C546F6F6C6B6974204D656E758F07014974656D20318F07024974656D20328F07"
			"034974656D20338F07044974656D2034", &c) == 0);
	EQ(c.alpha, "Toolkit Menu");
	CHECK(c.n_items == 4 && c.items[1].id == 2);
	EQ(c.items[3].text, "Item 4");
	CHECK(cat_policy(&c) == CAT_ACT_STORE_MENU);
	cat_terminal_response(&c, CAT_OK, hex, sizeof hex);
	EQ(hex, "810301250082028281830100");
	cat_envelope_menu_selection(2, 0, hex, sizeof hex);
	EQ(hex, "D30782020181900102");
	cat_envelope_menu_selection(2, 1, hex, sizeof hex);
	EQ(hex, "D30982020181900102" "9500");
	/* remove menu: null item */
	CHECK(cat_parse("D00D81030125008202818285008F00", &c) == 0 && cat_policy(&c) == CAT_ACT_REMOVE_MENU);
}

static void get_input_and_inkey(void)
{
	CHECK(cat_parse("D01B810301230082028182" "8D0C04456E746572203132333435" "91020505", &c) == 0);
	EQ(c.text, "Enter 12345");
	CHECK(c.min_len == 5 && c.max_len == 5 && cat_policy(&c) == CAT_ACT_UI_INPUT);
	cat_terminal_response_text(&c, "12345", hex, sizeof hex);
	EQ(hex, "810301230082028281830100" "8D06043132333435");
	c.qualifier = 0x03; /* UCS2 requested */
	cat_terminal_response_text(&c, "Ж", hex, sizeof hex);
	EQ(hex, "810301230382028281830100" "8D03080416");
	CHECK(cat_parse("D0148103012204820281828D0904446F20796F75203F", &c) == 0); /* GET INKEY yes/no */
	cat_terminal_response_text(&c, "y", hex, sizeof hex);
	EQ(hex, "810301220482028281830100" "8D020401");
	cat_terminal_response(&c, CAT_TERMINATED_BY_USER, hex, sizeof hex);
	EQ(hex, "810301220482028281830110");
}

static void select_item(void)
{
	CHECK(cat_parse("D040810301240082028182850E546F6F6C6B69742053656C6563748F07014974656D20318F07024974656D2032"
			"8F07034974656D20338F07044974656D2034" "100102", &c) == 0);
	CHECK(c.n_items == 4 && c.default_item == 2 && cat_policy(&c) == CAT_ACT_UI_SELECT);
	cat_terminal_response_item(&c, 3, hex, sizeof hex);
	EQ(hex, "810301240082028281830100" "900103");
}

static void events_and_local_info(void)
{
	CHECK(cat_parse("D00D810301050082028182990204" "05", &c) == 0);
	CHECK(cat_policy(&c) == CAT_ACT_ACK && cat_event_requested(&c, CAT_EV_IDLE_SCREEN) &&
	      cat_event_requested(&c, CAT_EV_USER_ACTIVITY) && !cat_event_requested(&c, CAT_EV_LANGUAGE));
	cat_envelope_event(CAT_EV_IDLE_SCREEN, NULL, hex, sizeof hex);
	EQ(hex, "D6079901058202" "0281");
	cat_envelope_event(CAT_EV_USER_ACTIVITY, NULL, hex, sizeof hex);
	EQ(hex, "D6079901048202" "8281");
	cat_envelope_event(CAT_EV_LANGUAGE, "de", hex, sizeof hex);
	EQ(hex, "D60B990107820282" "81AD026465");
	CHECK(cat_envelope_event(CAT_EV_LANGUAGE, NULL, hex, sizeof hex) == -1);
	/* PROVIDE LOCAL INFORMATION date/time: 2026-11-16 15:04:05 local, UTC-5 (-20 quarters) */
	CHECK(cat_parse("D009810301260382028182", &c) == 0 && cat_policy(&c) == CAT_ACT_LOCAL_INFO);
	cat_terminal_response_local_info(&c, 1794859445, -20, NULL, hex, sizeof hex);
	EQ(hex, "810301260382028281830100" "A607621161514050" "0A");
	CHECK(cat_parse("D009810301260482028182", &c) == 0);
	cat_terminal_response_local_info(&c, 0, 0, "en", hex, sizeof hex);
	EQ(hex, "810301260482028281830100" "AD02656E");
	CHECK(cat_parse("D009810301260082028182", &c) == 0 && cat_policy(&c) == CAT_ACT_REJECT); /* modem's job */
}

static void rejects_and_alpha_formats(void)
{
	CHECK(cat_parse("D0158103011500820281828" "50A476F6F676C652E636F6D", &c) == 0); /* LAUNCH BROWSER */
	CHECK(cat_policy(&c) == CAT_ACT_REJECT);
	cat_terminal_response(&c, CAT_BEYOND_CAPABILITIES, hex, sizeof hex);
	EQ(hex, "810301150082028281830130");
	char out[64];
	const uint8_t a81[] = {0x81, 0x02, 0x08, 0x97, 0x41};   /* base 0x400: 0x417 'З', GSM 'A' */
	cat_decode_alpha(a81, sizeof a81, out, sizeof out);
	EQ(out, "ЗA");
	const uint8_t a82[] = {0x82, 0x02, 0x04, 0x10, 0x87, 0x1B};  /* base 0x0410 + 7 = 'З'; ESC truncated */
	cat_decode_alpha(a82, sizeof a82, out, sizeof out);
	CHECK(!strncmp(out, "З", 2));
	const uint8_t gsm8[] = {'H', 'i', 0x1B, 0x65, 0xFF, 0xFF};
	cat_decode_alpha(gsm8, sizeof gsm8, out, sizeof out);
	EQ(out, "Hi€");
	const uint8_t packed[] = {0x00, 0xC8, 0x34};            /* DCS 00, "Hi" packed */
	cat_decode_text(packed, sizeof packed, out, sizeof out);
	EQ(out, "Hi");
	CHECK(cat_parse("", &c) == -1 && cat_parse("D0", &c) == -1 && cat_parse("D0058103", &c) == -1);
	CHECK(cat_parse("D003820281", &c) == -1); /* no command details */
	CHECK(cat_parse("ZZ", &c) == -1);
}

static void fuzz(void)
{
	unsigned s = 7;
	static const char *d = "0123456789ABCDEF";
	static const char *pieces[] = {"D0", "81", "8103", "0125", "8F", "8D", "85", "80", "82", "19", "91", "FF", "00", "7F"};
	char in[700];
	for (int it = 0; it < 20000; it++) {
		size_t n = 0;
		while (n < sizeof in - 8) {
			s = s * 1103515245u + 12345u;
			if ((s >> 16) & 1) {
				const char *p = pieces[(s >> 8) % 14];
				memcpy(in + n, p, strlen(p));
				n += strlen(p);
			} else { in[n++] = d[(s >> 4) & 15]; in[n++] = d[(s >> 9) & 15]; }
			if ((s & 0x3F) == 3) break;
		}
		in[n] = 0;
		if (cat_parse(in, &c) == 0) {
			cat_policy(&c);
			cat_terminal_response_text(&c, "abc ЖΩ€", hex, sizeof hex);
		}
	}
	CHECK(1);
}

int main(void)
{
	display_text();
	set_up_menu_and_selection();
	get_input_and_inkey();
	select_item();
	events_and_local_info();
	rejects_and_alpha_formats();
	fuzz();
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}
