CFLAGS = -std=c99 -O2 -Wall -Wextra -Werror -pedantic
test: test_calc
	./test_calc format-vectors.txt
test_calc: test_calc.c calc.c calc.h
	$(CC) $(CFLAGS) -o $@ test_calc.c calc.c -lm
clean:
	rm -f test_calc
.PHONY: test clean
