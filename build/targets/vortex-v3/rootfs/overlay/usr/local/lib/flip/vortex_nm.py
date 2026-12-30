"""What the Vortex V3's network programs share over NetworkManager: flip-wifi, flip-hotspot, and whatever shares the
phone's connection next (USB tethering). docs/platform/vortex-v3/SHARING.md."""
import contextlib
import fcntl
import ipaddress
import os
import re
import subprocess
import time

RUNTIME = "/run/NetworkManager/system-connections"
WIFI_LOCK = "/run/lock/flip-wifi-operation.lock"
WIFI = "wlan0"
SUBNETS = tuple("192.168.%d" % n for n in range(43, 51))        # 43 is Android's own for a hotspot


class Failed(Exception):
    pass


class Busy(Failed):
    """Another Wi-Fi change did not finish."""


def nmcli(*args, timeout=20, check=True, text_input=None):
    try:
        result = subprocess.run(["nmcli", *args], input=text_input, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise Failed("nmcli %s: no answer" % args[0]) from error
    if check and result.returncode:
        raise Failed("nmcli %s: %s" % (" ".join(args[:3]), result.stderr.strip() or result.returncode))
    return result


def terse(line):
    """nmcli -t fields: ':' separates them, '\\:' and '\\\\' are a field's own."""
    fields, field, escaped = [], "", False
    for char in line:
        if escaped:
            field += char
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append(field)
            field = ""
        else:
            field += char
    return fields + [field]


def keyfile_value(text):
    """A value as GLib's key file reads it back exactly."""
    return text.replace("\\", "\\\\").replace(" ", "\\s").replace("\t", "\\t")


def ssid_value(raw):
    return "".join("%d;" % byte for byte in raw)


def load_profile(name, *sections):
    """A profile that lives in /run only: each section is its header and lines. Returns its path."""
    path = os.path.join(RUNTIME, name + ".nmconnection")
    os.makedirs(RUNTIME, mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write("\n".join(line for section in sections for line in [*section, ""]))
    nmcli("connection", "load", path)
    return path


def wait_device(device, seconds=15):
    """NetworkManager can use the device (it appears a moment after the radio or the driver's mode)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for line in nmcli("-t", "-f", "DEVICE,STATE", "device", check=False).stdout.splitlines():
            if terse(line)[0] == device and terse(line)[1] != "unavailable":
                return
        time.sleep(0.5)
    raise Failed("%s did not come up" % device)


def radio(on):
    nmcli("radio", "wifi", "on" if on else "off")
    if on:
        wait_device(WIFI)


def radio_on():
    return nmcli("radio", "wifi").stdout.strip() == "enabled"


@contextlib.contextmanager
def wifi_change(seconds=60):
    """One change of the Wi-Fi radio at a time (Wi-Fi and the hotspot are one radio), or Busy."""
    os.makedirs(os.path.dirname(WIFI_LOCK), exist_ok=True)
    with open(WIFI_LOCK, "a") as lock:
        end = time.monotonic() + seconds
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise Busy("another Wi-Fi change did not finish") from None
                time.sleep(0.2)
        yield


def shared_ip():
    """The [ipv4] and [ipv6] sections of a connection whose devices use the phone's internet: NetworkManager gives
    them addresses and DNS (dnsmasq), forwards and masquerades. The network is one no interface of the phone overlaps.
    What they may reach on the phone itself is /etc/nftables.conf's, by interface name. IPv4 only, as the mobile
    data connection is."""
    used = [ipaddress.ip_interface(address).network for address in re.findall(
        r"\binet ([0-9./]+)", subprocess.run(["ip", "-4", "-o", "address"], capture_output=True, text=True).stdout)]
    for subnet in SUBNETS:
        if not any(ipaddress.ip_network(subnet + ".0/24").overlaps(network) for network in used):
            return ["[ipv4]", "method=shared", "address1=%s.1/24" % subnet], ["[ipv6]", "method=disabled"]
    raise Failed("no free network for the devices")
