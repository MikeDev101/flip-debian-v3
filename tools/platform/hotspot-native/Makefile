# Host build and checks of flip-hotspotd. The phone build is build/build-all.sh's line (see README.md).
CC ?= cc
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Werror

flip-hotspotd: flip-hotspotd.c
	$(CC) $(CFLAGS) -o $@ $<

arm: flip-hotspotd.c
	arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o flip-hotspotd.arm $<

check:
	python3 -B test_hotspotd.py

clean:
	rm -f flip-hotspotd flip-hotspotd.arm

.PHONY: arm check clean
