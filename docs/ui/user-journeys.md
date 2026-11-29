# Using the phone the way a person does

Parts can pass their tests while the phone fails the person holding it: a key held to scroll, digits pressed during a
call, a message arriving while something else is on screen. These are found only by using the phone as a user does,
with time (holds, repeats, fast typing, waiting) and with someone at the other end. The journey system stands in for
the user's hands, eyes and the other party, on the host and on the phone.

## Hands

- **Host**: timed key scripts with press, dwell and release (`FLIPUI_KEYSCRIPT`), run against the real ARM interface
  under qemu in a sandbox with synthetic fixtures (`tools/ux/journeys/harness.py`).
- **Phone**: `tools/acceptance/phone-journey/journey.py NAME` presses real keys on the connected handset, reads the
  real screen and checks the phone's own stores ([README](../../tools/acceptance/phone-journey/README.md)). A feature
  is verified on the phone when its journey passes there. `--publish` keeps the screens a journey marks (synthetic
  data only) in `screenshots/`.
- **Dial guard** (`tools/telephony/dial-guard`): while it is armed the radio adapter refuses every call and message to
  a number not on a short allow-list, and refuses emergency numbers absolutely, so injected keys can never place a
  real call.

## Eyes

- Pictures of both displays, on the host and on the phone.
- **State dump** ([state-diagnostics.md](state-diagnostics.md)): on the host the interface writes what a person would
  read (page title, visible rows and which is focused, the three softkey labels, notices, toasts, busy text, field
  contents masked where secret, whether anything is clipped). A test can then say "the third row is focused and the
  right key says Back" instead of comparing hashes.
- **Films** ([film/README.md](film/README.md)): the frames between two screens.
- Every capture is reviewed against [STANDARD.md](STANDARD.md) for alignment, truncation, wording, what the keys say
  and what is missing.

## The other end

- The phone texts itself: send, receive, notification, preview, outer display and unread counts in one journey
  (`tools/acceptance/check-sms-preview.py`).
- A far-end line driven by the host (`tools/telephony/far-end`) calls and texts the phone, answers its calls and
  decodes the key tones it hears; journeys such as `ringer`, `caller_place`, `smart_dial`, `two_calls`,
  `far_end_delete`, `share_photos` and `mms_heads_up` use it.
- The phone measures itself: the audio service's playback state and the vibrator's state show whether a ring or a
  buzz happened (journey `ringer`).

## The crawler

`tools/ux/journeys/crawl.py` (host): from Home it presses every key, as a tap and as a long press, in every state
reached, identifies states by the state dump, and continues until nothing new appears (bounded per app). At every step
it checks rules that hold everywhere: no crash or hang; the same keys reach the same state; something has the focus
and it is in view; no label is cut; a labelled softkey does something and an unlabelled one does nothing; Back
returns to the page before, as it was; End returns Home. Its output is a map of every state and transition and a list
of findings, each with the key path that shows it.

## Tasks

Per app, scripted with intent and checked at the far end: `tools/ux/journeys/tasks` on the host, the on-phone journeys
on the handset. What only a person can judge stays as hand lines in [acceptance/](acceptance/README.md).

## Feel and time

- Key to screen is measured on the phone (budget 50 ms; [held-keys.md](held-keys.md#key-to-screen)) and the time from
  an incoming call to its screen (journey `incoming_latency`, under 300 ms).
- Journey `stress`: missed calls and texts in a row from the far end (20 and 40 by default); every one must arrive in
  its store, the stores stay intact, the radio stays registered, and no daemon that handles them grows in memory or
  open descriptors.
