HOST_CC ?= gcc
ARM_CC  ?= arm-linux-gnueabihf-gcc
CFLAGS  ?= -O2 -Wall -Wextra -Werror -std=c11
ARM_CFLAGS ?= -static -Os -Wall -Wextra -Werror -std=c11
BUILD_DIR ?= /tmp/flip-bt-pair-build

SRCS = flip_bt_pair.c dbus_wire.c
HDRS = bt_pair_proto.h dbus_wire.h

.PHONY: all host arm clean

all: host arm

host: $(BUILD_DIR)/flip-bt-pair-host

arm: $(BUILD_DIR)/flip-bt-pair-arm

$(BUILD_DIR)/flip-bt-pair-host: $(SRCS) $(HDRS)
	@mkdir -p $(BUILD_DIR)
	$(HOST_CC) $(CFLAGS) -o $@ $(SRCS)

$(BUILD_DIR)/flip-bt-pair-arm: $(SRCS) $(HDRS)
	@mkdir -p $(BUILD_DIR)
	$(ARM_CC) $(ARM_CFLAGS) -o $@ $(SRCS)

clean:
	rm -rf $(BUILD_DIR)
