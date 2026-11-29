CFLAGS ?= -std=c99 -Wall -Wextra -Werror -pedantic -O2
SAN = -fsanitize=address,undefined -fno-omit-frame-pointer -g
CROSS ?= arm-linux-gnueabihf-

test: test_contacts.c contacts.c contacts.h test_contact_write_race.c
	$(CC) $(CFLAGS) $(SAN) -D_GNU_SOURCE -o test_contacts test_contacts.c contacts.c
	./test_contacts
	$(CC) $(CFLAGS) $(SAN) -D_GNU_SOURCE -Wl,--wrap=rename -o test_contact_write_race test_contact_write_race.c contacts.c
	./test_contact_write_race
	rm -f test_contacts test_contact_write_race

arm: contacts.c contacts.h flip-contacts.c
	$(CROSS)gcc $(CFLAGS) -c contacts.c -o contacts-arm.o
	$(CROSS)gcc $(CFLAGS) -static -s -o flip-contacts flip-contacts.c contacts.c

clean:
	rm -f test_contacts test_contact_write_race contacts-arm.o flip-contacts

.PHONY: test arm clean
