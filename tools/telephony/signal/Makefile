CFLAGS ?= -std=c99 -Wall -Wextra -Werror -pedantic -O2
test:
	$(CC) $(CFLAGS) -D_POSIX_C_SOURCE=200809L -fsanitize=address,undefined -g -o test_signal_level test_signal_level.c signal_level.c
	./test_signal_level
	rm -f test_signal_level
	python3 -I signal_conf.py 311480000000000 311 480 1839 1839 1839 | grep -q '^lte_rsrp -115 -105 -95 -85$$'
	python3 -I signal_conf.py 310260000000000 310 260 1 1 1 | grep -q '^lte_rsrp -128 -118 -108 -98$$'
	rm -rf __pycache__ ../carrierconfig/__pycache__
	@echo signal_conf OK
.PHONY: test
