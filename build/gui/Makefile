.DEFAULT_GOAL := flip-ui



# flip-ui: LVGL keypad GUI for the TCL flip (static armhf binary)
CC      = arm-linux-gnueabihf-gcc
AR      = arm-linux-gnueabihf-ar
CFLAGS  = -O2 -Wall -Wno-unused-parameter -DLV_CONF_INCLUDE_SIMPLE -I. -Ilvgl -I../input -I../../tools/ux/contacts -I../../tools/ux/clock-alarm -I../../tools/ux/clock-timer -I../../tools/ux/music -I../../tools/ux/radio -I../../tools/ux/calculator -I../../tools/ux/nanp -Ivterm/include

# Optional native DRM backend for mainline Linux targets.
ifeq ($(NATIVE_DRM),1)
CFLAGS += -DFLIP_HAVE_NATIVE_DRM -I/usr/include/libdrm
DRMOBJ = obj/native_drm.o
DRMLIBS = -L/usr/lib/arm-linux-gnueabihf -ldrm

obj/platform.o obj/native_drm.o: native_drm.h
endif

# Both kinds of build share obj/: the files the option changes are compiled again when it differs from the last
# build, so neither kind ever links, or silently keeps, the other's objects. Compared while this file is read, not by
# a rule that always runs: "make -q" must still say that a finished build is up to date (tools/ui-previews-parallel.sh).
DRMOPTION = NATIVE_DRM=$(NATIVE_DRM)
ifneq ($(shell cat obj/native-drm.option 2>/dev/null),$(DRMOPTION))
$(shell mkdir -p obj && echo "$(DRMOPTION)" > obj/native-drm.option)
endif
obj/platform.o obj/clock.o obj/shell.o: obj/native-drm.option
obj/native-drm.option:
	@mkdir -p obj
	@echo "$(DRMOPTION)" > $@

# Sorted: find's order is the directory's, which differs between checkouts, and the link order decides the
# binary's layout. A fresh clone must build the very file that runs on the phone.
LVSRC   = $(sort $(shell find lvgl/src -name '*.c'))
LVOBJ   = $(patsubst lvgl/%.c,obj/lvgl/%.o,$(LVSRC))
APPSRC  = main.c platform.c motion.c shell.c notice.c status_icons.c state_dump.c ui_components.c tones.c message_notifications.c outer_card.c inline_media.c bubble.c apps.c place.c menu.c call_tones.c wallpaper.c settings.c hotspot.c bt_status.c bt_player.c bt_receive.c bt_handsfree.c media.c contacts_app.c files.c alerts.c service.c sim_lock.c camera.c gallery.c music.c radio.c saved_list.c links.c web.c web_notice.c web_account.c font_roboto_14.c stock_softkeys.c low_battery.c first_boot.c minimal.c voicemail_notice.c visual_voicemail.c call_filter.c call_settings.c clock.c calculator.c font_calc_28.c font_calc_22.c note.c terminal.c font_symbols_22.c
APPOBJ  = $(patsubst %.c,obj/%.o,$(APPSRC)) obj/t9.o obj/contacts.o obj/mmi.o obj/dial_policy.o obj/alarm_rules.o obj/timer_rules.o obj/music_core.o obj/music_volume.o obj/stations.o obj/text_links.o obj/calc.o obj/nanp.o obj/textutil.o obj/dbus_wire.o

flip-ui: $(APPOBJ) obj/liblvgl.a obj/libvterm.a $(DRMOBJ)
	$(CC) -static -o $@ $(APPOBJ) obj/liblvgl.a obj/libvterm.a -lutil -lm $(DRMOBJ) $(DRMLIBS)

obj/liblvgl.a: $(LVOBJ)
	@rm -f $@                          # built anew: updating in place keeps the old member order
	$(AR) rcsD $@ $^

obj/lvgl/%.o: lvgl/%.c lv_conf.h
	@mkdir -p $(dir $@)
	@$(CC) $(CFLAGS) -c $< -o $@

obj/platform.o obj/apps.o obj/camera.o obj/terminal.o obj/media.o: ../tools/flip-ui-hook.h ../tools/flip-person.h

obj/%.o: %.c flipui.h lv_conf.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/t9.o: ../input/t9.c ../input/t9.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/contacts.o: ../../tools/ux/contacts/contacts.c ../../tools/ux/contacts/contacts.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/%.o: ../../tools/ux/links/links.h
obj/text_links.o: ../../tools/ux/links/links.c ../../tools/ux/links/links.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/textutil.o: ../../tools/ux/textutil/textutil.c ../../tools/ux/textutil/textutil.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/dbus_wire.o: ../../tools/platform/bt-pairing-agent/dbus_wire.c ../../tools/platform/bt-pairing-agent/dbus_wire.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@
obj/bt_status.o obj/bt_player.o: ../../tools/platform/bt-pairing-agent/dbus_wire.h

obj/calc.o: ../../tools/ux/calculator/calc.c ../../tools/ux/calculator/calc.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/nanp.o: ../../tools/ux/nanp/nanp.c ../../tools/ux/nanp/nanp.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/alarm_rules.o: ../../tools/ux/clock-alarm/alarm_rules.c ../../tools/ux/clock-alarm/alarm_rules.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/timer_rules.o: ../../tools/ux/clock-timer/timer_rules.c ../../tools/ux/clock-timer/timer_rules.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

obj/clock.o: ../../tools/ux/clock-alarm/alarm_rules.h ../../tools/ux/clock-timer/timer_rules.h
obj/contacts_app.o: ../../tools/ux/contacts/contacts.h
obj/calculator.o: ../../tools/ux/calculator/calc.h
obj/platform.o: ../tools/flip-device-state.h
obj/shell.o: ../tools/flip-jack.h wifi_quality.h
obj/low_battery.o: low_battery.h
obj/platform.o: ../../tools/platform/atomic-file/flip_write_file.h
obj/settings.o: ../../tools/platform/calling/flip_calling.h ../../tools/platform/settings/flip_read_setting.h ../../tools/platform/atomic-file/flip_write_file.h
obj/camera.o: ../tools/flip-camera-protocol.h

lvgl:
	./fetch-lvgl.sh

clean:
	rm -rf obj flip-ui

$(patsubst %,obj/lvgl/src/font/lv_font_montserrat_%.o,12 16 20 28): CFLAGS += -include font_latin.h
$(patsubst %,obj/lvgl/src/font/lv_font_montserrat_%.o,12 16 20 28): font_latin.h

obj/apps.o: ../../tools/ux/mmi/mmi.h ../../tools/ux/mmi/dial_policy.h ../../tools/telephony/emergency/ecc.h ../../tools/platform/bt-pairing-agent/bt_pair_proto.h
obj/mmi.o: ../../tools/ux/mmi/mmi.c ../../tools/ux/mmi/mmi.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@
obj/dial_policy.o: ../../tools/ux/mmi/dial_policy.c ../../tools/ux/mmi/dial_policy.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@
obj/music.o: ../../tools/ux/music/music_core.h ../../tools/ux/music/music_volume.h
obj/music_volume.o: ../../tools/ux/music/music_volume.c ../../tools/ux/music/music_volume.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@
obj/radio.o obj/saved_list.o obj/web.o: ../../tools/ux/radio/stations.h saved_list.h
obj/web.o obj/web_notice.o obj/web_account.o: ../tools/flip-web-protocol.h web.h
obj/stations.o: ../../tools/ux/radio/stations.c ../../tools/ux/radio/stations.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@
obj/music_core.o: ../../tools/ux/music/music_core.c ../../tools/ux/music/music_core.h
	@mkdir -p obj
	$(CC) $(CFLAGS) -c $< -o $@

# The Terminal: libvterm 0.3.3 vendored in vterm/ (MIT, vterm/README.md), the Terminus fonts in font_terminus.h
VTSRC   = $(sort $(wildcard vterm/src/*.c))
VTOBJ   = $(patsubst vterm/src/%.c,obj/vterm/%.o,$(VTSRC))
obj/vterm/%.o: vterm/src/%.c
	@mkdir -p obj/vterm
	$(CC) -O2 -std=c99 -Ivterm/include -Ivterm/src -c $< -o $@
obj/libvterm.a: $(VTOBJ)
	@rm -f $@
	$(AR) rcsD $@ $^
obj/terminal.o: vt_core.h font_terminus.h ../input/multitap.h     # its headers; built by the obj/%.o rule

# These two consumers share the durable-store CLI outcome contract.
obj/apps.o obj/message_notifications.o: store_outcome.h

# Scoped store outcome evidence is consumed by the dispatcher and store callbacks.
obj/platform.o obj/apps.o obj/message_notifications.o: job_completion.h
