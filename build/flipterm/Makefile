# The recovery console (static, armhf), built from the same terminal core, vendored libvterm and Terminus fonts as the
# GUI's Terminal (build/gui/vt_core.h, build/gui/vterm, build/gui/font_terminus.h): the repository alone builds it.
CC      = arm-linux-gnueabihf-gcc
VT      = ../gui/vterm
CFLAGS  = -O2 -Wall -Wextra -Wno-unused-parameter -I../gui -I../input -I$(VT)/include
VTOBJ   = $(patsubst $(VT)/src/%.c,obj/%.o,$(sort $(wildcard $(VT)/src/*.c)))

flipterm: flipterm.c ../gui/vt_core.h ../tools/flip-ui-hook.h ../tools/flip-person.h ../gui/font_terminus.h ../input/multitap.h $(VTOBJ)
	$(CC) $(CFLAGS) -static -o $@ flipterm.c $(VTOBJ) -lutil

obj/%.o: $(VT)/src/%.c                  # third-party code, unchanged: its own flags (as build/gui does)
	@mkdir -p obj
	$(CC) -O2 -std=c99 -I$(VT)/include -I$(VT)/src -c $< -o $@

clean:
	rm -rf flipterm obj
