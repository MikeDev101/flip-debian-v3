# Wallpaper

Settings › Display & Home › Wallpaper offers four solid presets, three archival photographs and Choose photo. Each row shows a
colour or a thumbnail and the active choice is marked at the right; moving the selection leaves Home as it is. Gallery
and the photo viewer offer the same Set wallpaper action in their Options. The setting affects the main display's
Home; the outer display keeps its clock and notification look.

Earthrise, Alpenglow and Desert Night are NASA and National Park Service photographs. Each ships as a panel-sized
RGB565 image and uses 128 KiB when selected.
[Image credits and reuse terms](../../build/rootfs-overlay/usr/share/flip/stock-media-NOTICE.md)

[Earthrise](239-home-earthrise-wallpaper.png) · [Alpenglow](240-home-alpenglow-wallpaper-dark.png)
· [Desert Night](241-home-desert-night-wallpaper.png) · [Picker](242-stock-wallpaper-choices.png)
· [Photo](185-home-photo-wallpaper.png)

A chosen photo is cropped as a copy to the Home content area (240 x 272) and dimmed behind the clock. The choice is one
private record written atomically; Home loads it once and does no background decoding. A failed conversion keeps the
previous wallpaper; an invalid record falls back to Default.

## Tests

- The ARM fixture: keypad selection, a failed write, a failed photo conversion, stock bitmap loading, missing stock
  media, previews that leave the saved choice alone, an invalid record. The native decoder produces the 240 x 272
  raster and keeps the previous file on bad input.
- On the phone: the picker shows the thumbnails before a choice; browsing leaves the preference file untouched; a
  keypad choice survives restarting the interface.

Phone thumbnails
· Phone, Earthrise
· Phone, Ocean
