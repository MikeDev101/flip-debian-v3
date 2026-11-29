# Held keys and focus motion

## Held keys

The shell times holds itself and ignores the keypad driver's repeat events (the driver repeats after 250 ms every
33 ms). Direction keys move at once on press; a hold waits 350 ms, then steps every 140 ms. A frame that comes late
applies one step, never a burst. Lists and grids stop at their ends, for taps and holds; pages of text scroll without a
focusable row. Erase stops as soon as its text or search field is empty.

Release, lid changes, page changes, busy work and pending collection loads stop a hold; its pending repeats cannot act
on a new page. The volume keys keep their own handling.

End opens Power after an 800 ms hold, on a one-shot timer that also checks the elapsed hold on release if rendering
is late. Lid movement cancels the hold. A short End returns Home with the display on.

Tests: the ARM fixture drives the real shell and LVGL with a deterministic clock (a flood of kernel repeats, a late
frame, release, list edges, covering pages, lid, pending data, busy work, safe erase, scrolling text). On the phone:
an injected 2.4 s hold from the top of Settings reached About phone and a second 0.7 s hold kept it selected; eight
950 ms End holds at different phases opened Power, and eight short presses after them returned Home.
`tools/acceptance/check-ui-navigation.py` compares the real framebuffer after single presses and holds (both list
ends, moving away from the last row, a return to Home, radio readiness) with the idle phone connected and the display
on. How a hold feels on the physical keypad has not been judged by hand.

Phone, Settings at the end of a held-key fixture
· [Light preview](178-held-settings-end.png) · [Dark preview](179-held-settings-end-dark.png).

## Focus motion

The text and fill of a row switch together when the selection moves; only the thin focus border fades. The default
LVGL theme's colour transition is disabled so it cannot blend the row behind the shell's text. A direction step
scrolls its selected row into view at once; the Gallery moves by whole rows and clips the margin around them.

Tests: a frame check samples both row interiors during a Settings Down press and counts intermediate colours (zero in
both themes; a frame may hold pixels of either settled state, to allow for sampling during a framebuffer write). This
measures emulator frames. On the phone, an instrumented build reached both ends of Settings, 38 contacts and a
12-photo Gallery: all 182 rendered frames showed the whole selection.

[Single move, light](film/fixed-focus-light.mp4) · [Single move, dark](film/fixed-focus-dark.mp4) ·
[Held navigation, light](film/fixed-hold-light.mp4) · [Held navigation, dark](film/fixed-hold-dark.mp4) ·
[Menu navigation](film/fixed-menu.mp4) · [Phone frames](film/held-focus-handset.png).

## Key to screen

`tools/acceptance/check-key-latency.py` samples, on the phone, pixels near the edges of the first two Settings rows
and checks that each alternating Up/Down press ends on its row; it reports timings only and returns to Home. On the
installed build, 24 Settings Up/Down presses measured from the input event to the first framebuffer change: median
2.79 ms, maximum 5.49 ms (budget 50 ms). Panel scan-out, animation completion and physical key feel are outside this
measurement.

Journey `key_latency` measures from the interface's side: for each press the interface records the time from the
kernel's stamp of the press to the frame after it reaching the panel (`/run/flip-ui/key-latency`, written only while
that file exists); twenty Down and Up presses in Settings must each be within the 50 ms budget.
