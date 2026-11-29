"""The Wi-Fi list (Settings > Network > Available networks) marks a secured network with a padlock. Measured on the phone's own screen: the
connected network heads the list; its signal mark holds the padlock's pixels exactly when the phone's supplicant
says the connection is secured. Its Details then name the kind of security in stock's words, as the supplicant
reports it, and show the address the phone's own interface has. The screens are not published (the network's name).
Needs Wi-Fi connected."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re

import journey as j

MENU_SETTINGS = j.digit("6")
MARK = (12, 63, 34, 81)                    # the first row's mark, a row with a second line (the interface's own layout)
BARE, LOCKED = 97, 149                     # pixels of a mark without and with the padlock (tests/test_wifi_lock_mark.py)
# the supplicant's key_mgmt of the connection -> the words Details must show (stock Settings wifi_security_*)
WORDS = {"NONE": "None", "WPA-PSK": "WPA/WPA2-Personal", "WPA2-PSK": "WPA/WPA2-Personal", "WPA2-PSK-SHA256": "WPA/WPA2-Personal",
         "FT-PSK": "WPA/WPA2-Personal"}


def run(phone):
    status = phone.ssh("wpa_cli -i wlan0 status 2>/dev/null; true")
    if "wpa_state=COMPLETED" not in status:
        raise j.JourneyError("Wi-Fi is not connected; this journey reads the connected network's row")
    secured = any(line.startswith("key_mgmt=") and line != "key_mgmt=NONE" for line in status.splitlines())
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000,{j.OK}:2000")       # Settings, Network (its first row)
    phone.expect("Network", "Airplane mode", "Wi-Fi", "Available networks")
    phone.focus_option("Available networks")                       # never OK on "Wi-Fi": that row is the switch
    phone.keys(f"{j.OK}:3500")
    phone.expect("Wi-Fi", "Connected", "Details", "Back")
    phone.expect_focus("Connected")                                # the first row: the connected network
    mark = j.Image.open(phone.last).convert("RGB").crop(MARK)
    pixels = mark.width * mark.height - max(count for count, _ in mark.getcolors(mark.width * mark.height))
    expected = LOCKED if secured else BARE
    if abs(pixels - expected) > 8:
        raise j.JourneyError(f"the connected network is {'secured' if secured else 'open'}: its mark should hold "
                             f"about {expected} pixels and holds {pixels}")
    phone.steps.append(f"the connected network is {'secured' if secured else 'open'}; its mark holds {pixels} pixels "
                       f"({LOCKED} with the padlock, {BARE} without)")

    # Details: the kind of security and the phone's address
    key = next((line[9:] for line in status.splitlines() if line.startswith("key_mgmt=")), "")
    if key not in WORDS:
        raise j.JourneyError(f"the supplicant reports a kind this journey has no words for: {key}")
    address = phone.ssh("ip -4 -o addr show wlan0 | sed 's/.* inet \\([0-9.]*\\).*/\\1/'").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", address):
        raise j.JourneyError("the phone's Wi-Fi interface has no IPv4 address")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Security", "Signal", "Status", "Connected", "IP address", "Back")
    seen = j.read(j.Image.open(phone.last))
    kind = WORDS[key].replace("/", " ").replace("-", " ").split()            # the words, as the reader gives them
    missing = [word for word in kind if not j.shows(seen, word)]
    if missing:
        raise j.JourneyError(f"Details does not name the security as {WORDS[key]!r} (not read: {missing})")
    digits = re.sub(r"\D", "", str(seen))
    if address.replace(".", "") not in digits:
        raise j.JourneyError("Details does not show the address the phone's Wi-Fi interface has")
    phone.steps.append(f"Details: Security {WORDS[key]} (the supplicant: {key}); the IP address is the interface's own")
    phone.home()
