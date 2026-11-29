#ifndef FLIP_T9_H
#define FLIP_T9_H
#include <stddef.h>
#define T9_MAX 24
#define T9_CHOICES 32
typedef struct {
    char digits[T9_MAX + 1];
    char choices[T9_CHOICES][T9_MAX + 1];
    size_t length;
    int count, choice, exact;
} T9;
int t9_load(const char *path);
void t9_reset(T9 *t);
int t9_digit(T9 *t, int digit);
void t9_backspace(T9 *t);
void t9_next(T9 *t);
const char *t9_word(const T9 *t);
#endif
