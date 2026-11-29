# Filmed keypad journeys

`tools/ux/journeys/film.py` films what happens between two screens: the built interface runs under qemu in the
sandboxed harness with synthetic fixtures and mocked commands, and the main display (and the outer display beside
it) is sampled about every 20 ms. Stills show where a screen ends up; a film shows the frames on the way there:
focus moving during a held key, a toast outliving its page, a softkey flashing for one frame.

Everything here is emulator output. Colours and in-between pictures are computed by LVGL and do not depend on
timing; how long each one stays on the panel does, so durations are emulator timing, not phone timing.

## Filming a journey

From the repository root:

    python3 -I tools/ux/journeys/film.py --binary build/gui/flip-ui --name NAME --keys "..." [options]

- `--keys`: a comma-separated key script. `CODE` presses and releases, `CODE:MS` waits MS after it, `CODE=1:MS`
  presses and holds, `CODE=0` releases, `0:MS` only waits.
- `--event 'MS:LINE'`: a radio event at film time MS (for example `'3000:+FLIPCALL: 4,1,1,"+15550100100"'` for an
  incoming call and `'5000:+FLIPCALL: idle'` for its end).
- `--theme dark`; `--gallery page-0|empty`; `--rows N` (extra synthetic threads, calls and contacts);
  `--mock-delay MS` (every mocked command answers late, at most 5 s); `--mock [MS:]NAME=TEXT` (a mocked command's
  output, optionally changed at MS).
- `--window START:END` (film seconds) or `--window kN+OFFSET:SECONDS` (after key-script item N; repeatable): full-size
  frames of one moment, written by the same run as the full strip.

Each run writes a video, a strip of every changed frame labelled with the key pressed last, and `NAME.txt` with the
time of every key (read from the interface's state dump). Output goes to `build/logs/film/` (not tracked).

Key codes: digits `1`..`9` are 2..10, `0` is 11, `*` 522, `#` 523, OK 28, left softkey 139, right softkey 48,
Back 158, End 116, Call 231, Messages 30, Contacts 138, Up/Down/Left/Right 103/108/105/106, lid 252 (`=1` closed).

The host test `tools/ux/journeys/test_film.py` (run by `tools/test-all.sh`) covers the tool itself.

## Close-ups kept here

Each close-up is a strip of frames from one route, filmed on an earlier build. It shows the failure that route
checks for; re-film the route to see the current build. Light theme unless the route says `--theme dark`.

| file | what the route checks | route |
|---|---|---|
| `D8-held-down-focus-off-screen.png` | a held Down keeps the selected row on screen while the list scrolls | `--keys "28,7,28:800,108=1:3000,108=0:600,103=1:3000,103=0:800"` (Settings) |
| `D8-long-lists.png` | the same in 41 threads and 42 calls | `--rows 40 --keys "30:1200,108=1:5000,108=0:600,103=1:5000,103=0:800"`; `--rows 40 --keys "231,139:1200,108=1:5000,108=0:600,103=1:5000,103=0:800"` |
| `D9-opening-focus-flash.png` | opening a conversation selects the newest message from the first frame | `--keys "30:400,28:1200,103:1500,108:1500"` |
| `D10-password-badge-t9.png` | the Wi-Fi password page shows its own input badge and softkeys from its first frame | `--keys "28,7,28,28,108,28:900,108,28:900,4:100,4:100,4:950"` |
| `D11-toast-over-incoming-call.png` | a toast does not stay over the incoming-call screen | `--keys "138,28,139,28:400,28:5000" --event '2700:+FLIPCALL: 4,1,1,"+15550100100"' --event '5000:+FLIPCALL: idle'` |
| `D12-t9-word-survives-call.png` | a call closes the T9 word being typed; the next digit starts a new word | `--keys "30:400,139:900,108:500,9,5,4:4000,0:5000,4:1500" --event '4000:+FLIPCALL: 4,1,1,"+15550100100"' --event '6000:+FLIPCALL: idle'` |
| `D13-end-call-closes-everything.png` | End on an answered call returns to the draft underneath | `--keys "30:400,139:900,108:500,5,4,6,6,7:3000,231:1500,0:2000,116:3000,10,7,8,6,4:1500" --event '4500:+FLIPCALL: 4,1,1,"+15550100100"' --event '7500:+FLIPCALL: 0,1,1,"+15550100100"' --event '10600:+FLIPCALL: idle'` |
| `D14-call-ended-swallows-keys.png` | digits typed while "Call ended" shows reach the dialler | `--keys "231:600,5,5,5:3500,6,7:6000" --event '3000:+FLIPCALL: 4,1,1,"+15550100100"' --event '4500:+FLIPCALL: idle'` |
| `D15-cancel-returns-to-options.png` | Cancel on a confirmation returns to the list, as in Contacts and Files | `--keys "30:400,28:400,139:400,108,108,108,108,28:900,48:800"` |
| `D16-volume-one-percent-steps.png` | a held key crosses a slider in about a second | `--keys "28,7,28,108,108,108,28:900,106=1:1500,106=0:500"` |
| `D17-dropdown-first-option-cut.png` | an open drop-down shows its first option whole | `--keys "28,7,28,108,108,108,108,28:900,108:400,28:700,108,108:400,28:900,28:700,158:400,158:800"` |
| `D18-theme-change-stale-list-dark.png`, `-light.png` | changing Appearance repaints the Settings list underneath | `--keys "28,7,28,108,108,108,108,28:900,108,108:400,28:700,108:400,28:1500,158:2500,103:800,103:800,158:2000"` (the light one from `--theme dark`) |
| `D19-dialer-long-number-overflow.png` | a 14-character number stays whole in the dialler | `--keys "231:600,2:60,3:60,4:60,5:60,6:60,7:60,8:60,9:60,10:60,11:60,522:60,523:60,2:60,3:600,48=1:3000,48=0:800,48:1000"` |
| `D20-gallery-right-stops-at-row-end.png` | a held Right moves on to the next Gallery row, as in the Menu | `--keys "28,9,28:1500,106=1:2500,106=0:1000,105=1:2500,105=0:1000"` |
| `D21-typing-during-draft-load.png` | digits typed while a draft loads never change its recipient | `--mock-delay 2500 --keys "30:3500,139:300,3,4:3500,0:1000"` |
| `D22-hold-stops-after-page-load.png` | a held key keeps moving after the Gallery loads its next page | `--gallery page-0 --keys "28,9,28:1500,108=1:6000,108=0:1500,103=1:6000,103=0:1500"` |
| `D23-sending-locks-composer.png` | the composer while a slow send is in progress | `--mock-delay 2500 --keys "30:3500,139:3500,28:300,0:5000"` |
| `D24-slow-list-blank-page.png` | a list that loads slowly shows its loading state, not an empty page with live softkeys | `--mock-delay 2500 --keys "30:3500,139:3500,28:300,0:5000"` |
| `D25-missed-call-no-trace.png` | a call missed with the lid closed is shown on Home when the lid opens | `--keys "252=1:11000,252=0:2500" --event '2500:+FLIPCALL: 4,1,1,"+15550100100"' --event '5500:+FLIPCALL: idle'` |
| `D26-call-history-time-under-scrollbar.png` | row times stay clear of the scrollbar | `--rows 40 --keys "231,139:1200,108=1:5000,108=0:600"` |
| `D27-placeholder-flash.png` | a picture already in the cache is drawn without a grey placeholder frame | `--keys "30:400,28:1200,103:1500,108:1500"` |
| `focus-move-8-frames.png` | one focus move: the row text and fill switch together, with no faded frame between | Settings, one Down (eight consecutive frames) |

Frames from the phone itself (the real framebuffer, instrumented build):

- `held-focus-handset.png`: held navigation to both ends of Settings, Contacts and Gallery, every frame with the
  selection whole.
- `gallery-scroll-clip-handset.png`: the Gallery grid during a scroll, tiles clipped above the caption.
- `call-end-returns-to-draft-light.png`, `-dark.png`: a synthetic call ended with End returns to the same draft.

Videos: `fixed-focus-light.mp4`, `fixed-focus-dark.mp4` (one focus move), `fixed-hold-light.mp4`,
`fixed-hold-dark.mp4` (held navigation), `fixed-menu.mp4` (the Menu grid), `call-answer-fixed.mp4` (Answer: while
the call connects only End is offered), `incoming-event-fixed.mp4` (the incoming-call screen following a radio event
written to a private copy of the journal).

## What filming cannot show

- The phone itself: panel timing, real frame rate, key repeat from the real keypad, and real scan, call, draft and
  send latencies. A mock delay is a chosen number, not a measured one.
- One slow command among fast ones: the mock delay applies to every mocked command at once.
- A command failing by exit status: a mocked command always exits 0, so only an output the screen treats as a
  failure can be filmed.
- Content after a Gallery page boundary: every page request gets the same mocked list.
- Real calls: answering reaches "Connected" only because the active state is injected; audio, in-call tones, hold
  and merge are not filmed.
