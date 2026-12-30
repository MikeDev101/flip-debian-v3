/* Host test for tools/vortex-keypad-light.h: gcc -Wall -I../tools test-keypad-light.c && ./a.out */
#include <assert.h>
#include <stdlib.h>
#include <unistd.h>

#include "vortex-keypad-light.h"

static int led(void)
{
	FILE *f = fopen(keypad_led, "r");
	int v = -1;

	assert(f && fscanf(f, "%d", &v) == 1);
	fclose(f);
	return v;
}

int main(void)
{
	char path[] = "/tmp/keypad-light-XXXXXX";
	int fd = mkstemp(path);

	assert(fd >= 0 && write(fd, "7\n", 2) == 2);
	close(fd);
	keypad_led = path;

	assert(keypad_light_tick(1000, 5000) == 5000);
	keypad_light(0, 1000);
	assert(led() == 0);				/* left lit by the last system: charging mode darkens it */
	keypad_light(1, 1000);
	assert(led() == 255);
	assert(keypad_light_tick(1000, 5000) == 5000);
	assert(keypad_light_tick(8000, 5000) == 3000);	/* wake up in time to darken it */
	keypad_light(1, 9000);				/* a key: ten more seconds */
	keypad_light_tick(11000, 5000);
	assert(led() == 255);
	keypad_light_tick(19000, 5000);
	assert(led() == 0);
	assert(keypad_light_tick(20000, 5000) == 5000);
	keypad_light(1, 21000);
	keypad_light(0, 22000);				/* lid closed */
	assert(led() == 0);
	unlink(path);
	puts("PASS: keypad light");
	return 0;
}
