CFLAGS ?= -std=c99 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -pedantic -O2
SAN = -fsanitize=address,undefined -fno-omit-frame-pointer -g
CROSS ?= arm-linux-gnueabihf-

test: test_cat.c cat.c cat.h
	$(CC) $(CFLAGS) $(SAN) -o test_cat test_cat.c cat.c
	./test_cat
	rm -f test_cat

arm: cat.c cat.h
	$(CROSS)gcc $(CFLAGS) -c cat.c -o cat-arm.o

clean:
	rm -f test_cat cat-arm.o

.PHONY: test arm clean
