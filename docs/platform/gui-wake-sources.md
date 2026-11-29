# What wakes the interface process

The GUI (`flip-ui`) sleeps in `poll` and wakes only for an event or a deadline that matters for what is visible. This
document lists its wake sources and when its once-a-second tick runs.

## The tick

`shell_tick` and `apps_tick` (clocks, battery, signal, toast and notice expiry, screen timeout, call timers) run
(`build/gui/main.c`, `tick_deadline`):
1. once a second while the main display is lit, while a call has a per-second deadline (`apps_needs_seconds`: call
   active, answer timeout armed, the ended-call page on top, the ring cadence), or while an event source below is
   unavailable (falling back to the tick rather than missing an event);
2. at each **wall-clock minute** while only the outer display is lit (its clock), and once at the moment the closed
   flip's outer display is due to go dark ([outer-display-timeout.md](outer-display-timeout.md)). The deadline is
   re-derived from `CLOCK_REALTIME` on every pass (never stored), and the tick runs when `time()/60` differs from the
   minute last shown, forward or backward, with a 20 ms margin for `time()` trailing `CLOCK_REALTIME`;
3. otherwise never on a timer. While the main display is dark the tick also runs after every event (key, lid, radio,
   data, battery, job, clock set), before the next frame, so an alert popup, low-battery warning, outer card or
   expired toast is current.

LVGL's own return value is used as is (no LVGL timer ready: no timeout). A dark display records nothing to redraw and
its refresh timer stays paused, layout included; lit again it is redrawn whole on the next pass (`plat_draw_lit`).
Previews keep drawing the outer display while it is off, so captures are unaffected.

| State | Wakes |
|---|---|
| Both displays dark, idle | none; one tick and render per event |
| Lid closed, outer display lit | about 2 per minute, one outer render per minute, until the outer display times out |
| Call in progress, any display | 1 per second |
| Main display on | 1 per second |

## Event sources

| Source | Trigger | Needed while dark |
|---|---|---|
| keypad and lid (evdev) | key or lid switch | yes, at once: a key wakes the screen, the lid swaps displays |
| radio events journal (`/run/flip-modem.events`) | flip-rild appends a line: call states, RING/CLIP, SMS, USSD, alert, NO CARRIER | yes, at once: a call or text lights the screen, an alert starts the alert job |
| power_supply uevents | battery level or charger change | yes: the low-battery warning vibrates and lights the screen |
| `timerfd` on `CLOCK_REALTIME` with `TFD_TIMER_CANCEL_ON_SET`, armed a year ahead | the wall clock is set | the outer clock follows a network-time or user change at once; without it, at most one minute late |
| Wi-Fi link (netlink `RTMGRP_LINK`), unrelated power events filtered | link messages | status icon only |
| time zone (inotify) | the zone files change | the zone is reloaded; clocks follow at the next tick |
| SIGCHLD self-pipe; job output pipes and deadlines (120 s, 600 s) | a child exits or writes | yes (job reaping, the camera owner) |
| SIGTERM/SIGINT on the same self-pipe | shutdown | yes: a signal between the quit check and `poll` cannot leave the loop asleep (drafts and calls are saved) |
| page-local: camera socket, gallery directory, alert vibration, USSD wait, SMS draft autosave | while those pages run | yes |

The radio journal is watched by name through the shared `build/tools/flip-file-watch.h`: the file itself while it
exists, its directory only while it does not. A rename over it, a hard-linked old inode, rotation to `.1` and deletion
show on the watched inode as a move, deletion or link-count change, after which the name is looked up again; the
directory watch is added before the file watch and the file is read after attaching, so nothing written in between is
lost. Other files replaced in /run (the radio status snapshot, the property store) do not wake the GUI. flip-mobiled
watches its input files the same way.

Deadlines that must not move with the wall clock use `CLOCK_MONOTONIC` (`plat_now_ms`; call, answer and ended
timeouts, job deadlines; [ui-time.md](ui-time.md)).

## Media while the screen is dark

Timers that update visible labels during playback and recording keep running if the screen times out during them:
video frames (16 ms), the player clock (250 ms), an inline voice note (500 ms), the recorder clock (100 ms). They are
not idle-standby sources (something must be playing or recording), but they wake the process for labels nobody sees.
Stock keeps the screen on while a video plays; for audio and recording the clocks could pause with the display and
catch up when it comes back. Not done.

## Proven

- Host: the scheduler across 12 scenarios and every preview route with no visual difference; `tools/ui-radio-events-test.sh`
  (journal replacement, rotation, a hard-linked old inode, neighbouring-file churn with no wake, startup with no
  journal, partial records); `tools/ui-dark-draw-test.sh`.
- On the phone, in an isolated namespace with fake framebuffers: GUI wakes with both displays dark went from 1.02 per
  second to 0, and lid-closed idle from 1.04 to 0.07; the outer clock, a keypad wake, an incoming call, an alert, the
  battery warning and shutdown all arrive; the journal watch keeps delivering calls through replacement.
- Not measured: the whole phone's wakeups and drain in each state ([wakeups.md](wakeups.md)). The flip-ui share of a
  system measurement is the change of `voluntary_ctxt_switches` in `/proc/$(pidof flip-ui)/status` over the interval,
  taken with the lid open and closed. Standby drain depends mostly on whether the system suspends.
