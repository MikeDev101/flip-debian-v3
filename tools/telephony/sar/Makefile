CFLAGS ?= -std=c99 -Wall -Wextra -Werror -pedantic -O2
CROSS ?= arm-linux-gnueabihf-
test:
	$(CC) $(CFLAGS) -fsanitize=address,undefined -g -o test_wifi_sar test_wifi_sar.c wifi_sar.c
	./test_wifi_sar
	rm -f test_wifi_sar
arm:
	$(CROSS)gcc $(CFLAGS) -static -s -o flip-wifi-sar flip-wifi-sar.c wifi_sar.c
clean:
	rm -f test_wifi_sar flip-wifi-sar
.PHONY: test arm clean
