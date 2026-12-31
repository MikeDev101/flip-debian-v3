# Settings: the map

Agreed with the owner 2026-12-30, in place of the thirteen categories that had grown by accident. One rule: **a setting is where
the person would look for its subject**, once, and no page exists for a single setting. `entries[]` in `build/gui/settings.c`
is this map: it draws the pages and is what the search looks through, so a row added there is on its page and is found.

| Main list | Rows |
|---|---|
| Network | Airplane mode, Wi-Fi, Wi-Fi networks, Mobile network (mobile data, roaming, facts), Hotspot & tethering (Hotspot, USB tethering, Bluetooth tethering, USB networking) |
| Bluetooth & USB | Bluetooth, Pair new device, Saved devices, Visible to others, USB file transfer |
| Calls | HD Calling, Answer options, Speed dial, Blocked calls, Call forwarding, Call waiting |
| Sound & vibration | Volume, Ringtone, Call vibration, Message tone, Message vibration, My sounds, System sounds |
| Notifications | On the lock screen, Sensitive notifications, Message previews, Emergency alerts |
| Display & Home | Brightness, Screen timeout, Appearance, Wallpaper, Shortcuts |
| Security | Screen lock, SIM lock |
| System | Date & time, Predictive text, Battery, Storage, Minimal mode, Power |
| About phone | My phone number, Status, Hardware, Software, Legal info, E-Label |

- **HD Calling is under Calls**, not Mobile network: it is about calls, over Wi-Fi too (owner). Battery is under System (owner).
- **Not offered, not shown:** a row the phone, the carrier or minimal mode has no use for is left out of its page and of the
  search. A phone with neither USB nor Bluetooth tethering has plain "Hotspot" in Network, without a page between.
- **Call waiting is a page of its own**, not a switch in Calls: opening it asks the network, which takes seconds.
- **Gone:** the "English" language row (nothing to choose), and Terminal text size (the Terminal's own Options have Zoom).
- Settings of one app stay in that app: Messages, Clock.

## Search

Digits typed on the main list search every page by the words of a row's title, letters as on the keys. A row of another page has
its page's name under it. OK on a row that opens a page opens it; on a switch, a choice or a fact it opens the page the row is
on, with the row focused, and **changes nothing**. Back returns to the search as it was. The Messages settings are not
searched here; the choices inside a page that another file draws are listed by name only (`.title` without an action).
