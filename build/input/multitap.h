/* The keypad's multi-tap letters, the same in every text entry: the GUI's fields, its Terminal and the recovery
 * console (build/flipterm). Key 1 punctuation, 2-9 letters then the digit, 0 a space then 0; MULTITAP_SYMBOLS for
 * the symbol key (* or Messages). A repeated press within MULTITAP_MS replaces the character before. */
#ifndef MULTITAP_H
#define MULTITAP_H
#define MULTITAP_MS 900
static const char *const multitap_letters[10] = {
	" 0", ".,?!1'\"-_@/:;()", "abc2", "def3", "ghi4", "jkl5", "mno6", "pqrs7", "tuv8", "wxyz9"
};
static const char multitap_symbols[] = "-|/\\~$&<>=+*\"'`^%#!?()[]{};:_@";
#endif
