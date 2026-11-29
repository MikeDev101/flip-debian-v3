# shellcheck shell=bash
# Shared helpers for the flip phone host tools. Source this file.
FLIP_IP=172.16.42.1
FLIP_HOST_IP=172.16.42.2
FLIP_TOOLS=$(dirname "$(realpath "${BASH_SOURCE[0]}")")
# BindAddress: the phone is reached from the USB link's own address only. Without it, while the host had not yet
# configured a freshly enumerated link, 172.16.42.1 was looked up through the default route and another network's
# host answered (seen 2026-11-19: "Permission denied (publickey)" from a machine that was not the phone).
FLIP_SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
	-o ConnectTimeout=5 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o BatchMode=yes
	-o BindAddress=$FLIP_HOST_IP)
# Host sudo for configuring the USB link: a cached sudo, or an askpass helper (SUDO_ASKPASS, or this host's
# private ~/.config/flip-sudo/askpass when it exists; the password never lives in the repository).
[ -n "${SUDO_ASKPASS:-}" ] || [ ! -x "$HOME/.config/flip-sudo/askpass" ] || export SUDO_ASKPASS="$HOME/.config/flip-sudo/askpass"

# An image for boot or recovery must carry that partition's own AVB footer (tools/avb-footer.py --name): the
# bootloader resets in a loop, unlocked or not, on an image made for the other partition.
flip_image_fits() {  # PART IMG -> 0, or the reason on stderr and 1
	case "$1" in boot|recovery) ;; *) return 0 ;; esac
	local name
	name=$(python3 -I "$FLIP_TOOLS/avb-footer.py" --name "$2") || { echo "$2 has no AVB footer: $1 would not boot" >&2; return 1; }
	[ "$name" = "$1" ] || { echo "$2 is made for $name, not $1: the bootloader resets on it; use the image made for $1" >&2; return 1; }
}
flip_ssh() {
	flip_link || return 255
	local rc=0; ssh "${FLIP_SSH_OPTS[@]}" root@$FLIP_IP "$@" || rc=$?
	# ssh's own keepalive timeout is below LogLevel=ERROR: without this a lost session ends with no message.
	[ "$rc" != 255 ] || echo "flip: ssh to the phone ended with 255 (session lost or refused, or the command exited 255)" >&2
	return "$rc"
}

# host side of the USB network: find the phone's RNDIS interface (gadget serial
# "flip-debian") and make sure it has 172.16.42.2 (NetworkManager usually does it via DHCP).
flip_hostif() {
	for d in /sys/class/net/*; do
		[ -e "$d/device" ] || continue
		drv=$(basename "$(readlink -f "$d/device/driver")" 2>/dev/null)
		case "$drv" in rndis_host|cdc_ether)
			usbdev=$(readlink -f "$d/device/..")
			[ "$(cat "$usbdev/serial" 2>/dev/null)" = flip-debian ] && { basename "$d"; return 0; } ;;
		esac
	done
	return 1
}
flip_sudo() { sudo -n "$@" 2>/dev/null || { [ -n "${SUDO_ASKPASS:-}" ] && sudo -A "$@"; }; }
flip_net_up() {
	local ifc; ifc=$(flip_hostif) || return 1
	ip -4 addr show dev "$ifc" | grep -q "$FLIP_HOST_IP" && return 0
	flip_sudo ip link set "$ifc" up || return 1
	flip_sudo ip addr add $FLIP_HOST_IP/24 dev "$ifc"
}
# True when the phone's address is reached over the phone's USB link (configuring the link first). Every tool that
# talks to the phone (ssh, rsync, the rescue console, nc) goes through this: these tools trust whatever answers.
flip_link() {
	local ifc; flip_net_up >/dev/null 2>&1; ifc=$(flip_hostif) || return 1
	ip -o route get "$FLIP_IP" from "$FLIP_HOST_IP" 2>/dev/null | grep -q " dev $ifc " && return 0
	echo "flip: the phone's address is not on its USB link (link down or not configured)" >&2; return 1
}

# what is the phone doing right now?  debian | rescue | android | brom | preloader | usb-gadget | absent
flip_state() {
	if lsusb | grep -q '0e8d:0003'; then echo brom; return; fi
	if lsusb | grep -q '0e8d:2000'; then echo preloader; return; fi
	if lsusb | grep -q '1bbb:'; then echo android; return; fi
	if lsusb | grep -q '1d6b:0104'; then
		flip_net_up >/dev/null 2>&1
		if flip_ssh true 2>/dev/null; then echo debian; return; fi
		if flip_link 2>/dev/null && timeout 3 bash -c "echo > /dev/tcp/$FLIP_IP/23" 2>/dev/null; then echo rescue; return; fi
		echo usb-gadget; return
	fi
	echo absent
}

# Run a command in the rescue ramdisk (busybox telnetd, no auth). Stdout is exactly the command's output (stdout
# and stderr share the console), stdin is /dev/null, and the status is the command's own; 125 means the reply was
# not framed completely (connection lost, deadline FLIP_RESCUE_WAIT+10 s passed, no rescue console).
flip_rescue_sh() {
	flip_link || return 1
	python3 - "$FLIP_IP" "${FLIP_RESCUE_PORT:-23}" "${FLIP_RESCUE_WAIT:-5}" 3< <(printf '%s' "$*") <<'FLIP_RESCUE_PY'
import base64
from collections import deque
import ipaddress
import math
import os
import re
import secrets
import select
import shlex
import socket
import sys
import time


class TransportError(Exception):
    pass


active_reply = None


def write_all(data):
    view = memoryview(data)
    while view:
        count = os.write(1, view)
        if not count:
            raise TransportError("output closed")
        view = view[count:]


class Reply:
    def __init__(self, begin, end, payload, queue):
        self.begin, self.end = begin, end
        self.payload, self.queue = payload, queue
        self.buffer = bytearray()
        self.started = False
        self.line_start = True
        self.tail = b""
        self.telnet = "data"
        self.verb = None
        self.sent_payload = 0

    def emit(self, data):
        data = self.tail + bytes(data)
        if data:
            write_all(data[:-1])
            self.tail = data[-1:]

    def flush_failure(self):
        if self.started:
            self.emit(self.buffer)
            self.buffer.clear()
            write_all(self.tail)
            self.tail = b""

    def telnet_data(self, raw):
        result = bytearray()
        for byte in raw:
            value = None
            if self.telnet == "iac":
                if byte == 255:
                    value = 255
                    self.telnet = "data"
                elif byte in (251, 252, 253, 254):
                    self.verb, self.telnet = byte, "option"
                elif byte == 250:
                    self.telnet = "sb"
                else:
                    self.telnet = "data"
            elif self.telnet == "option":
                if self.verb in (251, 253):
                    self.queue.appendleft(["control", memoryview(bytes((255, 254 if self.verb == 251 else 252, byte)))])
                self.telnet = "data"
            elif self.telnet == "sb":
                if byte == 255:
                    self.telnet = "sb-iac"
            elif self.telnet == "sb-iac":
                self.telnet = "data" if byte == 240 else "sb"
            elif byte == 255:
                self.telnet = "iac"
            else:
                value = byte
            if value is not None:
                result.append(value)  # the console runs with -opost: no CR/NL or tab translation to undo
        return result

    def feed(self, raw):
        self.buffer.extend(self.telnet_data(raw))
        prefix = self.end + b":"
        while True:
            split = self.buffer.find(b"\n")
            if split < 0:
                if not self.started:
                    if len(self.buffer) > len(self.begin):
                        self.buffer.clear()
                        self.line_start = False
                elif self.buffer:
                    data = bytes(self.buffer)
                    possible = prefix.startswith(data) or (
                        data.startswith(prefix) and re.fullmatch(rb"[0-9]{0,3}", data[len(prefix):]))
                    if not (self.line_start and possible):
                        self.emit(data)
                        self.buffer.clear()
                        self.line_start = False
                return None
            line = bytes(self.buffer[:split])
            del self.buffer[:split + 1]
            if not self.started:
                if self.line_start and line == self.begin:
                    self.started = True
                    if self.payload:
                        self.queue.append(["payload", memoryview(self.payload)])
            elif self.line_start and line.startswith(prefix) and re.fullmatch(rb"[0-9]{1,3}", line[len(prefix):]):
                code = int(line[len(prefix):])
                if self.sent_payload != len(self.payload):
                    raise TransportError("completion arrived before all command bytes were sent")
                if code > 255 or self.tail != b"\n":
                    raise TransportError("invalid completion frame")
                self.tail = b""  # only the newline added by the framing printf
                return code
            else:
                self.emit(line + b"\n")
            self.line_start = True


def main():
    global active_reply
    host, port, wait = sys.argv[1:]
    ipaddress.ip_address(host)
    port, wait = int(port), float(wait)
    if not 1 <= port <= 65535 or not math.isfinite(wait) or not 0 <= wait <= 3600:
        raise TransportError("invalid port or wait")
    with os.fdopen(3, "rb") as source:
        command = source.read(4 * 1024 * 1024 + 1)
    if len(command) > 4 * 1024 * 1024:
        raise TransportError("command too large")
    payload = base64.encodebytes(command)
    token = secrets.token_hex(16)
    begin, end = ("FLIP_BEGIN_" + token).encode(), ("FLIP_END_" + token).encode()
    # The command runs from a private RAM file with stdin from /dev/null, so nothing it reads can consume the rest
    # of its own script. A failure to receive or decode it is reported as 125, never as the command's status. The
    # file's first line deletes it, so a command cut off by the deadline (the shell is killed before its own rm)
    # leaves nothing behind (rescue, 2026-11-18: one file per timed-out command was left in /tmp).
    inner = ("set -o pipefail; printf '\\n" + begin.decode() + "\\n'; " +
             f"if f=$(mktemp) && {{ echo 'rm -f \"$0\"'; head -c {len(payload)} | base64 -d; }} > \"$f\"; " +
             "then sh \"$f\" </dev/null; rc=$?; else rc=125; fi; [ -z \"$f\" ] || rm -f \"$f\"; " +
             "printf '\\n" + end.decode() + ":%s\\n' \"$rc\"")
    prelude = "stty -echo -opost || exit 125; exec sh -c " + shlex.quote(inner) + "\n"
    deadline = time.monotonic() + wait + 10
    queue = deque([["prelude", memoryview(prelude.encode())]])
    reply = Reply(begin, end, payload, queue)
    active_reply = reply
    with socket.create_connection((host, port), timeout=min(wait + 10, 3)) as peer:
        peer.setblocking(False)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TransportError("deadline expired before completion")
            readable, writable, _ = select.select([peer], [peer] if queue else [], [], remaining)
            if readable:
                try:
                    data = peer.recv(8192)
                except BlockingIOError:
                    continue
                if not data:
                    raise TransportError("connection closed before completion")
                code = reply.feed(data)
                if code is not None:
                    return code
            if writable and queue:
                try:
                    count = peer.send(queue[0][1][:65536])
                except BlockingIOError:
                    continue
                if not count:
                    raise TransportError("connection closed while sending command")
                if queue[0][0] == "payload":
                    reply.sent_payload += count
                queue[0][1] = queue[0][1][count:]
                if not queue[0][1]:
                    queue.popleft()


try:
    raise SystemExit(main())
except BrokenPipeError:
    raise SystemExit(141)
except (OSError, ValueError, TransportError) as error:
    if active_reply is not None:
        try:
            active_reply.flush_failure()
        except BrokenPipeError:
            raise SystemExit(141)
    print("rescue transport: " + str(error), file=sys.stderr)
    raise SystemExit(125)
FLIP_RESCUE_PY
}

# The dead-man's heartbeat, as root's own regular file: through the shared /run helper (never through a link another
# user planted), plain touch on an older root without it (golden).
FLIP_HEARTBEAT='if . /usr/local/lib/flip/flip-run.sh 2>/dev/null; then run_mark /run/flip-heartbeat; else touch /run/flip-heartbeat; fi'
