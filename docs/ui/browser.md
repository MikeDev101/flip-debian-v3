# Web browser

Owner, 2026-12-29: add a web browser on a modern engine, preferably something like Firefox. **Decision, the same day: a
custom variant of Firefox for this interface, for its extensions.** State: on the
phone since 2026-12-29, driven there with its own keys.

## How it is built

```
flip-ui (build/gui/web.c)  <- socket, shared picture ->  flip-web (build/web)  <- Wayland ->  Debian's firefox-esr + flip.cfg
```

- `web.c`: the app Browser. Its own pages (start page with bookmarks, address entry, Options, typing) and the picture of the web page.
- `flip-web`: a small Wayland server (C, one file) for one program. It puts Firefox's windows and lists into one 240x272 picture, draws the
  pointer, and passes keys, clicks and text on. Messages: `build/tools/flip-web-protocol.h`. Firefox draws the next picture only after the
  interface took the last, at most one per 17 ms; hidden, it draws none, and after 5 s it is stopped (SIGSTOP) until the page is seen again.
- `flip.cfg`, `flip-prefs.js`, `userChrome.css`: Firefox without its own bars and dialogs, phone layout, telemetry off, and the part inside Firefox
  that talks to flip-web (title, address, loading, the field in use and its kind).
- `flip-browser` (started by `flip-hookd`, never in Minimal mode): Firefox runs as its own user `flip-web`, without capabilities, in a scope of
  1000 MB, first to go when memory runs out. The profile is `/var/lib/flip-web/profile`, copied at the first start from a prepared one.
- The prepared profile (`tools/ux/web/profile.sh`, 85 MB) is two starts old. It takes away most of a new profile's background work, which was
  a download of certificate lists. The list of intermediate certificates is off (`flip.cfg`): only sites that forget to send theirs need it. The list of
  withdrawn certificates stays on.

| Key | On a web page |
|---|---|
| Arrows | move the pointer, faster when held; at the edge the page scrolls |
| OK | press; in a text field it opens typing (a password is hidden) |
| Back | the page before; from the first page, out. The browser stays 10 minutes, and its page is on the start page |
| 2 / 8 | a screen up / down |
| 4 / 6, 1 / 3, 0 | back / forward, smaller / larger, address |
| Browser key (Vortex V3, below SOS) | From anywhere: the open or minimized page, else the start page. Nothing in minimal mode, on a locked phone or during a pop-up |
| End | Minimize or Close browser. End once more is Home, the page minimized |
| Options | Address, Reload or Stop, Forward, bookmark, Bookmarks, tabs, Zoom, Share, Minimize, Close browser |

**Minimized** (the owner's wish, 2026-12-30): Home is shown, and Browser in the Menu opens the page itself, as it was. It stays until it is closed, over a
call too; it stands still unless it plays something, but it keeps its memory. If the phone ended it for lack of memory, its page is loaded again.

A call ends a browser that was left with Back and plays nothing. Captures: 1158-1199.

The shared pop-up (`page_busy`) says "Starting browser..." on the web page, Extensions and Mozilla account until the browser can be used (Cancel leaves the page), and
"Closing browser..." after Close browser until it has ended, then Home is shown; End does not wait for it.

## Sound, notifications, Mozilla account

State: on the phone since 2026-12-30 (UTC); before that tried on the PC with real Firefox, interface and flip-audiod together (`tools/ux/web/ui.sh`).
Video, 960x540 on the phone: MP4 (H.264, with Debian's `libavcodec61`) 136 of 647 pictures dropped, WebM 326 of 2537. A short sound or a silent video is not in Now playing, only what Firefox itself counts as media.

- **Sound**: Firefox -> ALSA output `flip-sound.so` (`asound.conf`, by `ALSA_CONFIG_PATH`) -> mixer in flip-web (`sound.c`) -> a flip-audiod stream that flip-ui
  opens and hands over, so the browser's user can ask nothing else of the audio service. One thing plays at a time: a page that begins to play pauses the music
  and the other way round; a page's beep never stops music. A call or alarm pauses the page, and it goes on after. A browser that plays is neither stopped nor ended.
- **Now playing** (`music.c`) shows what a page plays: play/pause, next and previous if the page has them, the headset button, Options > Open page.
- **Notifications** (`web_notice.c`): a site's question is asked on a page of the interface; what it sends is a phone notification with the message tone.
  Only while the browser runs: there is no push to a browser that has ended.
- **Mozilla account** (`web_account.c`; start page or Options): sign in on Mozilla's own page, pages open on other devices, Options > Send to device on a web page. A page sent here
  opens in a tab and is told as a notification. Only tabs are synced: passwords, bookmarks and history are neither fetched nor changed.

Tried with a pretended account (`FLIP_WEB_ACCOUNT=1`). Never tried: a real account (signing in, a page arriving, signing out), a video's sound against its picture.

## Files

A web page or PDF that was received, or is in Files, opens here: the interface hands flip-web the open file, and flip-web keeps the only copy Firefox can read
([links.md](links.md)).

## Extensions

Options > Extensions, or the last row of the start page. **Add extensions** opens Mozilla's shop, addons.mozilla.org, the only place they can come from.
What a new extension may do is asked on a page of the interface; it is allowed with the left key, never with OK. OK on an extension
opens its pop-up; its Options are Open, Settings, Turn on or off, Remove.

- **A pop-up fills the browser's page**, over the web page, and acts on that page as in Firefox (`flip.cfg`, class `Popup`, on Firefox's own
  `BasePopup`). If its content is wider than the screen it is made smaller, down to a half; keys 1 and 3 change its size. Back closes it.
- An extension that opens a window of its own (Bitwarden's) gets the whole page too; Back closes that window.
- The shop hides extensions not made for Android from a phone's browser, Bitwarden among them. This Firefox is the desktop's, where they work, so the shop alone sees a
  desktop browser; all other sites see a phone.
- Firefox is not ready before its first pictures were taken; they now are while its page is not shown, so it starts while an address is typed.

On the PC, 2026-12-29, real Firefox 153: uBlock Origin 1.78.2 and Bitwarden 2026.11.3 added from the shop; uBlock's pop-up named the open page and what it blocked
there, its settings opened; Bitwarden's first pages, its request for one more permission, and its own window. On the phone, the same day, both were added from the shop and their pop-ups opened.

| On the phone, bbc.com | |
|---|---|
| Processor time of a reload (22 s), uBlock Origin on, four reloads | 37.5-39.1 s |
| The same, off, two reloads | 32.4-33.5 s |
| Memory (PSS), several tabs, uBlock Origin off / on | 800 / 818 MB |
| With Bitwarden too, its pop-up open | 845 MB, 990 MB free |
| Bitwarden: from Add to the question, 28 MB over Wi-Fi | under 25 s |

So on this page the ad blocker costs about 15 % more processor time, not less: it blocked few requests there. Pages full of advertising were not measured.

Not tried: logging in to Bitwarden, filling in a password, passkeys, an
extension's entries in Firefox's context menu (there is no such menu here), updates of extensions.

## The graphics chip: not used

Measured on the phone, 2026-12-29, endless scrolling of a long text page, 992 pictures: 12 ms of processor time each. Firefox's own drawing threads
(Renderer, WRRenderBackend, WRSceneBuilder, SwComposite, Compositor) are about 4 ms of it; the rest is page layout, moving the picture and housekeeping. The chip starts to save
processor time above about 3 ms a picture, and Firefox on it would need Mesa built for Wayland and buffer sharing in flip-web. On real pages the cost is
the page itself: 23 s of processor time to open BBC News, of which drawing was under 0.5 s.

## Our Firefox on the phone, 2026-12-29

Off screen, from a temporary folder, Wi-Fi, on the charger, arm64 `firefox-esr` 153.9, driven by `tools/ux/web/drive.py`. One run each unless
said; the folder is deleted.

| | |
|---|---|
| Ready, files not in memory / in memory | 9.7-10.0 s (three starts) / 5.5-5.7 s (two starts) |
| example.com after asking | 3.3 s |
| BBC News: loaded | 11.0 s |
| Wikipedia, "Flip phone" / "Linux": loaded | 5.1 s / 4.2 s |
| Processor time in the first 25-30 s | 30-38 s (all threads), then about 0.1 s a second |
| Memory still free, least seen | 1178 MB of 1555 |
| Scrolling a long text page, no cap | 150 pictures/s; now capped at the screen's rate (53/s on the PC) |
| Covered 20 s | 1 picture |
| Battery | 27.3-28.6 C |

Sandbox without user namespaces: every content process, the socket, media and utility processes run with a seccomp filter
(`Seccomp: 2`) and `NoNewPrivs`; the namespace layer is missing. The separate user makes up for part of that: he reads nothing of the owner's.

## Not covered yet

On the phone: the Mozilla account signed in, the headset button and the outer display for a page, a call during browsing, the lid, standby and battery use with a page open,
mobile data, a kill for lack of memory. Anywhere: downloads and file upload, a site that asks for
camera, microphone or place.

## Test it

- `docker build -t flip-web-dev tools/ux/web`, then `tools/ux/web/pc.sh OUT COMMANDS` (Firefox alone) and `tools/ux/web/ui.sh` (in the interface).
- `tests/test_web_ui.py`: the interface's part with a stand-in for Firefox (`tests/web_stub.py`).
- `tools/ux/web/phone.sh`: the trial on the phone from a temporary folder.
- Install: `scripts/vortex-browser-install.sh BUILT WEB_PROFILE_TAR [--dry-run]`.

# Earlier: which engine

## What the phone gives it

MT6739: four Cortex-A53, 949 MHz fixed; 1719 MiB RAM, about 1550 available with the interface idle; no swap and no zram in the
kernel; 10 GB free. Display 240x320, dumb buffers only (no GPU driver), so every pixel is drawn by the processor.
`CONFIG_USER_NS` is off. One Python integer loop takes 6.89 s on the phone and 0.26 s on the PC (26 times).

## Engines, Debian 13 arm64

| | Firefox ESR 153.9 | WebKitGTK 2.54.5 | Chromium 156 |
|---|---|---|---|
| Debian security support | yes | yes | yes |
| Fits 240 px wide | yes | yes | no: the page was laid out wider than the screen and cut off |
| example.com, second start: processor time after 10 s | 3.6 s | 0.9 s | 1.4 s |
| BBC News, second start: processor time after 10 s | 5.4 s | 3.0 s | not measured |
| Wikipedia article, second start, after 10 s | 5.3 s | 3.9 s | 3.0 s |
| Memory, all processes (PSS), the three pages | 459-542 MB | 265-419 MB | 383-433 MB (two pages) |
| Disk with a compositor, on our rootfs (apt's own estimate) | 656 MB | 627 MB | 763 MB |

WPE WebKit would suit an embedded screen best, but Debian leaves its security fixes out of trixie. GeckoView (Firefox for
Android's engine) exists for Android only.

How measured: Docker on the PC (amd64), cage with a headless pixman output, 240x264, page scale 0.75, four processors,
one run each, processor time of the whole container (compositor included), live pages. WebKit ran in a small Python GTK window, not a finished browser. The
Wikipedia page had a moving donation banner, which costs time for as long as it is shown. These are numbers of the PC.

## On the phone, 2026-12-29

Firefox ESR 153.9 and WebKitGTK 2.54.5 (arm64) from a temporary folder, off screen (cage, headless, 240x264, scale 0.75), over
Wi-Fi, on the charger. Scripts: `tools/ux/browser-trial`. One run each; the picture was looked at about every 1.5 s, so
times are that coarse. The folder was deleted afterwards.

| | Firefox | WebKit |
|---|---|---|
| Tap to readable example.com, nothing cached in memory | 11 s | 9 s |
| The same, started before | 8 s | 6 s |
| Very first start, new profile | 14 s, then busy in the background: 162 s of processor time within 100 s | 6 s |
| Wikipedia article readable, from launch | 11 s | 8 s |
| BBC News: heading / lead photo, from launch | 9 s / 19 s | 8 s / 19 s |
| Processor time for the whole BBC News run (75 s / 60 s) | 61 s | 37 s |
| Own memory (cgroup anon), example.com / BBC News | 233 / 303 MB | 93 / 195 MB |
| Scrolling a long text page once settled | 62 frames/s, worst gap 24 ms | 62 frames/s, worst gap 23 ms |
| Scrolling while still starting | 28 frames/s, one stop of 1.7 s | 62 frames/s |

No process was killed for memory; Firefox's cgroup peaked at 602 MB, file cache included. Battery 28.3-29.1 C. Mobile data dropped 4 s
after the first (failed) try and stayed off: a fault also seen on 2026-12-26 without a browser (GAPS 98). The interface
and the telephone services kept their processes.

Not covered: showing it on the real display (frame rates are the page's own callbacks, not frames seen on the panel), keys,
video, sound, extensions, several tabs, a call during browsing, battery use, mobile data.
