CFLAGS ?= -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined
SRC ?= hfp_ag.c
test: test_hfp_ag
	./test_hfp_ag
	python3 test_flip_hfp.py
test_hfp_ag: test_hfp_ag.c $(SRC) hfp_ag.h
	$(CC) $(CFLAGS) -I. -o $@ test_hfp_ag.c $(SRC)
clean:
	rm -f test_hfp_ag
.PHONY: test clean
