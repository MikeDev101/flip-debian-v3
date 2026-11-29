/* The stock calculator's arithmetic and states (TCL com.android.calculator2, docs/ui/calculator.md): two operands and
 * an operator, chaining, arity's result format. No allocation, no locale; the interface only shows what it holds. */
#ifndef FLIP_CALC_H
#define FLIP_CALC_H
#include <stdbool.h>
#include <stddef.h>

enum calc_key {
	CALC_0, CALC_1, CALC_2, CALC_3, CALC_4, CALC_5, CALC_6, CALC_7, CALC_8, CALC_9,
	CALC_POINT, CALC_SIGN, CALC_ADD, CALC_SUB, CALC_MUL, CALC_DIV, CALC_EQUAL, CALC_CLEAR, CALC_CLEAR_ALL
};
enum calc_state { CALC_FIRST = 2, CALC_SECOND = 4, CALC_RESULT = 16 };   /* stock mCurrentState values */

#define CALC_TEXT 32
struct calc {
	enum calc_state state;
	char first[CALC_TEXT];    /* the first operand, plain ("-1234.5", "1.2E15", "NaN" after an error carried on) */
	char op;                  /* '+', '-', '*', '/' or 0 */
	char second[CALC_TEXT];   /* the second operand, plain, "" while none */
	char result[CALC_TEXT];   /* the result once evaluated ("Error" for Infinity and NaN), "" otherwise */
};

void calc_init(struct calc *c);
void calc_key(struct calc *c, enum calc_key key);
/* arity Util.doubleToString(value, length, 6) as the stock evaluator calls it (11, or 12 for a negative value) */
void calc_format(double value, char *out, size_t size);
/* a plain operand or result as shown: thousands separators, "−" for the minus, "×" "÷" "−" "+" for an operator */
void calc_display(const char *plain, char *out, size_t size);
const char *calc_operator(char op);
#endif
