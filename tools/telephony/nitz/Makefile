CC ?= cc
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Werror
all: flip-nitz
flip-nitz: flip-nitz.c nitz.c sntp.c nitz.h sntp.h mcc_iso.h ../../platform/settings/flip_read_setting.h
	$(CC) $(CFLAGS) -o $@ flip-nitz.c nitz.c sntp.c
test: flip-nitz test_nitz.c
	$(CC) $(CFLAGS) -fsanitize=address,undefined -o test_nitz test_nitz.c nitz.c && ./test_nitz
	$(CC) $(CFLAGS) -fsanitize=address,undefined -o test_sntp test_sntp.c sntp.c && ./test_sntp
	$(CC) $(CFLAGS) -fsanitize=address,undefined -Dioctl=fake_ioctl -Dclock_settime=fake_clock_settime -Dclock_gettime=fake_clock_gettime -o test_rtc test_rtc.c nitz.c && ./test_rtc
	./tool-test.sh
clean:
	rm -f flip-nitz test_nitz test_sntp test_rtc
.PHONY: all test clean
