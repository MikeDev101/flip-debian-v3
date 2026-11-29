/* Calculator: stock com.android.calculator2 as TCL made it for the keypad (docs/ui/calculator.md). The arithmetic,
 * the states and the number format are tools/ux/calculator/calc.c; this page shows them and maps the keys. */
#include "flipui.h"
#include "calc.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

LV_FONT_DECLARE(flip_font_calc_28);
LV_FONT_DECLARE(flip_font_calc_22);
/* The display lines: 28 px, 22 px when that is what fits (the longest operand, "× −9,999,999,999", does not at 28). */
static const lv_font_t *const display_fonts[] = {&flip_font_calc_28, &flip_font_calc_22};
struct calculator { struct calc calc; lv_obj_t *first, *second, *result; };

static void show(page_t *p)
{
	struct calculator *c = p->ctx;
	char number[96], line[112];
	calc_display(c->calc.first, number, sizeof number); page_text_fit(c->first, number, display_fonts, 2);
	calc_display(c->calc.second, number, sizeof number);
	snprintf(line, sizeof line, "%s %s", calc_operator(c->calc.op), number);
	page_text_fit(c->second, c->calc.op ? line : "", display_fonts, 2);
	calc_display(c->calc.result, number, sizeof number);
	snprintf(line, sizeof line, "= %s", number);
	page_text_fit(c->result, c->calc.result[0] ? line : "", display_fonts, 2);
	/* stock left Clear / right Clear All, in our softkey roles: the right key erases (stock's Clear) and is Back
	 * once there is nothing to erase; Clear All on the left */
	bool nothing = c->calc.state == CALC_FIRST && !strcmp(c->calc.first, "0");
	page_set_softkeys(p, "Clear All", "=", nothing ? "Back" : "Erase");
}
static void press(page_t *p, enum calc_key key) { calc_key(&((struct calculator *)p->ctx)->calc, key); show(p); }
static void erase(page_t *p)
{
	struct calculator *c = p->ctx;
	if (c->calc.state == CALC_FIRST && !strcmp(c->calc.first, "0")) page_pop(); else press(p, CALC_CLEAR);
}
static void clear_all(page_t *p) { press(p, CALC_CLEAR_ALL); }
/* stock onKeyDown: digits, * point, # plus-minus, Up minus, Down plus, Left divide, Right multiply, OK equals */
static bool key(page_t *p, int code)
{
	enum calc_key k;
	if (code >= K_1 && code < K_0) k = (enum calc_key)(CALC_1 + (code - K_1));
	else if (code == K_0) k = CALC_0;
	else if (code == K_STAR) k = CALC_POINT;
	else if (code == K_POUND) k = CALC_SIGN;
	else if (code == K_UP) k = CALC_SUB;
	else if (code == K_DOWN) k = CALC_ADD;
	else if (code == K_LEFT) k = CALC_DIV;
	else if (code == K_RIGHT) k = CALC_MUL;
	else if (code == K_OK) k = CALC_EQUAL;
	else return false;
	press(p, k);
	return true;
}
static void destroyed(page_t *p) { free(p->ctx); }

void calculator_open(void)
{
	struct calculator *c = calloc(1, sizeof *c);
	if (!c) { shell_toast("Unavailable"); return; }
	page_t *p = page_push("Calculator");
	if (!p) { free(c); return; }
	calc_init(&c->calc);
	p->ctx = c; p->on_key = key; p->on_destroy = destroyed; p->on_left = clear_all; p->on_right = erase;
	page_inset(p);
	c->first = page_text_role(page_label(p->root, "", &flip_font_calc_28), PAGE_TEXT_END);
	c->second = page_text_role(page_label(p->root, "", &flip_font_calc_28), PAGE_TEXT_END);
	c->result = page_text_role(page_label(p->root, "", &flip_font_calc_28), PAGE_TEXT_END | PAGE_TEXT_ACCENT);
	/* the stock key legend (its pad picture): the arrows' operators, * the point, # plus-minus */
	page_text_role(page_label(p->root, LV_SYMBOL_UP " -    " LV_SYMBOL_DOWN " +    " LV_SYMBOL_LEFT " \xc3\xb7    "
				  LV_SYMBOL_RIGHT " \xc3\x97\n* \xc2\xb7    # \xc2\xb1", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
	show(p);
}
