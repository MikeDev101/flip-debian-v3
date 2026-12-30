# Graphics on the Vortex V3

Owner, 2026-12-29: look at graphics acceleration, for the interface as well as the browser.

## Where a frame's time goes (measured on the phone, kernel #183)

Moving in the Menu, 24 fast key presses in 2.7 s: `flip-ui` used 0.03 s in its own code and 1.00 s inside the kernel. Frames
follow each other about 68 ms apart (15 a second); key to screen 74-81 ms median, budget 50 ms.

| Part of one frame | Time |
|---|---|
| LVGL draws | about 1 ms (0.03 s over about 30 frames) |
| Copy into the display buffer | 0.15 ms |
| **Driver converts 32-bit to 16-bit colour, three single-byte reads per pixel from uncached memory** | **30.4 ms** |
| Panel transfer over its serial link, processor idle | 30-44 ms, mostly 36 |

So the interface has nothing for a graphics chip to speed up; the conversion is what costs. Reading a line at a time into cached
memory takes 2.1 ms with the same result for all 16.7 million colours: `kernel-patches/vortex-v3/display/`. The panel's link is then the
limit, for a graphics chip too.

**#184 is on the phone since 2026-12-29 00:57** (owner's yes; `artifacts/vortex-v3-display/build/images/k184.img`, sha256 94de319b...,
#183's modules). Rollback: `scripts/vortex-flash-boot.sh artifacts/vortex-v3-pm/build/images/k183f.img`.

| Menu, same scripted keys | #183 (one run) | #184 (six runs) |
|---|---|---|
| Processor use, 14 slow keys / 24 fast keys | 16 % / 38 % of a core | 3-6 % / 7-8 % |
| Kernel time, 24 fast keys | 1.00 s | 0.15-0.18 s |
| Key to screen, slow keys, median | 74 ms | 46-49 ms |
| Key to screen, fast keys, median | 81 ms | 46-49 ms in three runs, 94-97 ms in three |
| Shortest usual time between frames | 68 ms | 51 ms (some 68 and 85) |

The forecast of 38 ms a frame was wrong: frames start only on a 17.07 ms beat (51, 68, 85 ms are 3, 4 and 5 of them), so a
40 ms frame waits for the third. About 20 frames a second, not 26. Two beats, 29 a second, should be possible if the
next frame is prepared while the last one is being sent; not tried. The fast runs with 94-97 ms drew more frames
(19-20 key times for 24 keys); why is not known.

Checked: the picture (owner, by eye), services, mobile data and Wi-Fi up, screen sleep after 59 s and wake, no display error in the log. Not
checked: calls, the camera's preview, long use.

Later, if wanted: let the display engine read 32-bit pixels itself and drop the conversion, not tried.

## The graphics chip

PowerVR GE8100, BVNC 22.49.21.16, registers 0x13000000, interrupt SPI 226. Off today: no driver, power or clock for it.

- **Kernel:** mainline's `powervr` driver (in our 6.18) needs small patches for this chip.
- **Firmware:** Imagination publishes none for it, and the stock `rgx.fw` speaks another interface. A free one exists since
  2026-12-16: [phhusson/Imagination_Rogue](https://github.com/phhusson/Imagination_Rogue) (GPL-3.0). Its author reports 48 of 49 of
  the project's Vulkan tests on a K-Touch i9, the same MT6739. Their notes say vendor sources and firmware were consulted for
  this chip, unlike the clean-room rest; the owner decides whether that matters before anything is published.
- **Mesa:** the `pvr` Vulkan driver plus a device entry from the same project; OpenGL ES through Zink, ES 2.0 announced with Mesa
  26.1. Debian 13 has Mesa 25.0, so we would build our own.
- **Power and clock:** domains MFG0 (0x338, status bit 4) and MFG1 (0x33C, bit 31), clock mux `CLK_CFG_1` bits 24-25, gate 31. A public
  patch for the K-Touch i9 has them: [phhusson/gki_world](https://github.com/phhusson/gki_world). Stock runs 290 MHz at 1.05 V up to 450
  or 570 MHz at 1.15 V, by chip variant; 218 MHz from the system PLL is the careful first step.

What it could bring: 3D and page drawing in the browser, video scaling. Not: Firefox's start or page scripts, which are
processor work, nor more than about 29 frames a second. Open question that decides its use for Firefox: which OpenGL ES version
Firefox's renderer needs, against what Zink offers on this chip.

Steps: (1) power, clock and `powervr` as a module in one test kernel, firmware built from source, chip off unless loaded;
(2) the project's Vulkan tests, off screen; (3) Mesa with Zink, a page drawn by Firefox with and without it, times and battery
current compared; (4) keep it only if it wins.

The same gki_world repository has MT6739 work that matters to us beyond graphics: hardware H.264/HEVC decoding, system sleep, and a
temperature driver. Not reviewed.

### Test build, 2026-12-29

| Part | State before the phone test below |
|---|---|
| Kernel #185: #184 plus the chip in the device tree | built, `artifacts/vortex-v3-gpu/build/images/k185.img`, same exported symbols as #184; not flashed |
| `mt6739-gpu-power.ko` (ours): clock and two power domains, in the vendor's published order (`clk-mt6739-pg.c`), 218.4 MHz | built, not run |
| `powervr.ko`: mainline plus `kernel-patches/vortex-v3/gpu/0002`-`0006` | built, not run |
| Mesa 27.0-devel, d6ad437c: Vulkan `pvr`, OpenGL ES through Zink, for `/opt/vortex-gpu` | built, never loaded |
| `testGpuFwVulkan`: off-screen tests that check every pixel | built, not run |
| Firmware `powervr/rogue_22.49.21.16_v1.fw` (sha256 dba8f245...) | built from source, two builds identical, not run. Same size and device description as the author's own build, but its code differs; cause not checked (their compiler comes from Ubuntu) |

From scratch: `build/targets/vortex-v3/gpu/sources.sh` (pinned; written but not run from empty yet), `build-firmware.sh`, `build-mesa.sh`, `build-tests.sh`;
the kernel with `build-kernel.sh`, then `make modules`. The phone also needs Debian's `libvulkan1` and `libdrm2`.

Both kernel drivers would be loaded by themselves once installed under `/lib/modules`; for the test they go to `/run` and are
loaded by hand, so a restart always gives a phone without them. The power driver cannot be unloaded. Left out: one Mesa patch
(clears of layered images, does not apply without Mesa's history) and the kernel's firmware version query, without which
Mesa turns layered rendering off.

### On the phone, 2026-12-29 (owner's yes; `scripts/vortex-gpu-test.sh`): it draws

The first tests computed but every drawing hung, exactly 1/16 into the picture. The cause was Mesa, not the firmware: this
chip uses version 1 of the "simple parameter format" (one block of tiles covers the picture), and upstream Mesa lays out version 2
(16 blocks). The firmware repository's Mesa patch only names the chip; the author's Mesa tree (`phhusson/mesa`, pinned in
`sources.sh`) has the layout. The earlier suspicion here, the firmware's memory settings, was wrong. How it was found:
`firmware-state-dump.patch` (no memory fault, memory idle, tile position 3,3 of 16x16).

With that Mesa and the unchanged firmware, kernel #185, everything loaded from memory:

- 57 different tests run at 218 MHz: 52 pass (8 of them with the state-dump build of the same firmware), 3 are skipped (features the
  driver does not offer), 2 fail. Of 10 repeated at 364 MHz, 9 pass every time (`contexts` below).
- **`partial-render` fails** (hang and recovery, wrong image): scenes so heavy that the chip's scene buffer overflows.
- **`contexts` fails often**: programs at once, each with its own memory; a computing job gives wrong results without any error.
  Counted at 364 MHz: 3, 6 and 7 programs pass 8 of 8 runs, 8 programs 1 of 8, 10 programs 4 of 8. The chip holds 7 address
  spaces, so the fault is in the firmware's reuse of one for another program. Cleaning all caches at that moment did not help. Not fixed.
- Not run: `memory` (takes most of the phone's memory), `sparse`, `stress`, the recovery tests, anything on the display.

| Work (median) | 218 MHz | 364 MHz |
|---|---|---|
| Fragment, 210M steps | 3789 ms | 2274 ms |
| Geometry, 1M triangles | 688 ms | 417 ms |
| Copies, 128 MiB | 588 ms | 355 ms |
| Smallest render, submit to done | 2.8 ms | 2.0 ms |

Battery temperature stayed at or below 29.4 C. Power use was not measured. #185 stays on the phone; after a restart no driver is
loaded and services, Wi-Fi and mobile data are up.

### OpenGL, and whether it is worth using (2026-12-29, 364 MHz, off screen)

`build/targets/vortex-v3/gpu/gl-menu.c` draws 240x320 frames with OpenGL ES (3.1, Mesa's Zink on `pvr`) and with plain C on one
processor core, and compares them. All 62.98 million pixels are equal. Milliseconds a frame, 200 frames each:

| Scene | Chip, each frame awaited | Chip, kept busy | of that, processor busy | One processor core alone |
|---|---|---|---|---|
| Menu: 12 icons, 180 letters, blended | 10.4 | 6.3 | 5.5 | **1.4** |
| Page: a scrolled picture | 10.3 | 6.3 | 5.4 | **0.4** |
| Effect: average of 25 points per pixel | 32.1 | 28.1 | 5.2 | **6.2** |
| Arithmetic: 64 rounds per pixel | 101.5 | 95.6 | 5.1 | **85.4** |

Reading a finished frame back costs another 6.4 ms; handing it to the display directly would avoid that and was not tried. The chip needs
about 5 ms of processor time a frame just to be told what to draw, more than the processor needs to draw the menu or page
itself. The stock top speed (450 or 570 MHz, by chip variant) would be at most 1.6 times as fast: enough only for the last row, against one
of four cores. Not measured: power, where the chip could still win in long arithmetic; Firefox itself.

On this screen size the chip makes neither the interface nor ordinary pages faster. The interface's real limit is the panel link (below).

### Installed, for chosen programs only (2026-12-29)

Owner: "Even with a bit of a latency penalty, I would prefer to keep the CPU free for other useful tasks. Keep the graphics available and
try to use it selectively."

**Less processor time a frame.** Mesa asked the kernel for seven buffers and a render target set for every frame and gave them back.
`mesa-reuse-memory.patch` keeps them for the next frame. Every pixel still matches, and the 44 tests repeated all pass.

| Milliseconds a frame, 364 MHz | Before | Now |
|---|---|---|
| Processor busy, each frame awaited (four scenes) | 4.5-4.8 | 2.7-2.8 |
| Processor busy, chip kept busy | 5.0-5.5 | 3.0-3.3 |
| Menu, each frame awaited | 10.4 | 8.5 |
| Reading the frame back | 6.4 | 3.9 |

This is the program's own processor time; kernel threads working for it are not in it. So the chip frees the processor when drawing a
frame would cost it more than about 3 ms: the effect (6.2) and arithmetic (85) rows above, not the menu (1.4) or a scrolled page (0.4).

**On the phone** (`scripts/vortex-gpu-install.sh install | remove | status`, needs #185 or later):
- `vortex-gpu.service` loads the drivers after the interface, 364 MHz (VCORE is at 1.15 V, stock's voltage for 450 MHz and more). If the
  phone ever stops while loading them, they stay off from then on.
- The chip has no power or clock while idle (runtime status `suspended`). Battery use was not measured.
- `vortex-gpu-run PROGRAM` starts a program on the chip; every other program draws with the processor. At most six get the chip at
  once because of the fault with eight; a program without one starts as usual. Checked as the interface's user: 18 of 18 runs right, six at a time.
  A program that makes several graphics devices itself counts as one, so this limit does not cover it.
- Nothing uses it yet. First candidates, not measured: Firefox, the camera's preview.

## The inner panel's link: towards 60 frames a second (2026-12-29)

The panel refreshes at 60 Hz, but a picture takes about 38 ms to send. The link's clock is not the reason: `CLK_CFG_6` selects 124.8 MHz, the
fastest the chip offers here, which gives 62.4 MHz on the wire (the panel type is rated about 62.5, from memory, no datasheet at hand).
Data alone would take 19.7 ms; the rest is pauses, as chip select is raised around each transfer.

| Setting | Picture sent in (median, scripted keys) |
|---|---|
| Boot loader's (timing 0x00117700) | 38.4 ms |
| Shortest pauses (0x00007700), tried on #185 and set back | 28.5 ms |
| Chip select kept low (bit 7 of the pixel format) | not tried; 19.7 ms at best, 50 frames a second |
| Two data pins (bit 4, and the panel's command 0xE7) | not tried; about 10 ms at best. The second pin is the one that marks commands, so it is wired |

With 28.5 ms some keys were slow (longest 643 ms against 93) and fewer were counted; one run, cause not known. The picture was not looked at.

**Kernel #186** (`artifacts/vortex-v3-gpu/build/images/k186.img`, sha256 61961036..., flashed 2026-12-29 03:03 with the owner's yes): #185 plus
`display/0002-inner-panel-link-settings.patch`, which puts these settings in `/sys/module/vortex_dbi_dma/parameters/`. Its defaults send
what #185 sends. Same exported symbols as #185.

Five rounds of the same scripted keys on #186, the owner watching (their verdict on the picture: pending). One run each; the defaults are back.

| Round | Setting | Send time: least / median / most |
|---|---|---|
| 1 | Boot loader's | 30.6 / 45.3 / 46.3 ms |
| 2 | Shortest pauses | 27.4 / 32.1 / 44.3 ms |
| 3 | and chip select kept low (0x88a) | 25.4 / 28.5 / 41.9 ms |
| 4 | and two data pins (0x89a, 0xE7) | 25.0 / 30.3 / 41.9 ms |
| 5 | as 3, processor sleep states off | 25.7 / 28.5 / 41.4 ms |

**The picture (owner, by eye, second run with a pause after each round):** 1, 2 and 3 ok; 4 bad: "colors look wrong, items look larger than they
should"; 5 ok. In the first run the screen "freaked out" around 4. A slow first key press (330-640 ms) happens with the
boot loader's setting too.

**Why the times spread:** the controller waits for the panel's tearing signal before each picture (`DBI_TECON` = 1; every frame ends at a steady point
of a 17.07 ms beat). The time is a wait of 0-17 ms plus the sending, so sending alone takes about 24.7 ms in round 3 and 30 in round 1.

| Sending alone | Beats a picture | Frames a second |
|---|---|---|
| 30 ms (boot loader's), plus 2-5 ms of work between pictures | 2-3 | 20-29 |
| 24.7 ms (round 3) | 2 | 29 |
| about 12 ms (two data pins, if they work) | 1 | up to 58.6, the panel's own beat |

**Why two pins did nothing:** the panel was told to take two, but the controller also needs 16 bits per transfer (`DBI_ROICON` bit 6, as in the factory
driver `ddp_dbi.c`), so it kept sending on one: a wrong picture at the old speed, as seen. That
the picture changed shape at all means the panel does take the two-pin command.

**Kernel #187** (`k187.img`, sha256 1799bea8..., flashed 2026-12-29 03:14 with the owner's yes) has round 3's setting as its standard and sets up two pins
fully (`link_two_lanes`). Same scripted keys, one run:

| | Round 3 | Two pins, set up fully |
|---|---|---|
| Sending, least | 24.8-25.1 ms | **12.3 ms** |
| Key to screen, median, slow and fast keys | 38-47 ms | 27-62 ms (three of four 27-33) |
| Picture (owner) | ok | "No visible corruption" |

Two pins are on since then, until the next restart. The median frame still takes two beats: a commit waits until its picture is out, so the next
one is drawn and converted too late for the following beat.

**Kernel #188** (`k188.img`, sha256 51600052..., flashed 2026-12-29 03:19 with the owner's yes): two pins as the standard, and
`0003-inner-panel-overlap.patch`, which converts the next picture into a second buffer while the last one is being sent.

- While something moves, a picture goes out on nearly every beat: of about 200 pictures in the scripted menu round, 154 came one beat (17.07 ms) after
  the last one, about 58 a second; before, two beats were the best. Owner: "looks ok. the UI transitional effects are more visible".
- Three simulated lid closings: dark each time, back in 0.17-0.19 s, no error. Owner: no glitching, the screen turned off and woke as expected.
- Services, Wi-Fi and mobile data up after the restart; nothing failed.
- **The interface's key-to-screen time (`key-latency`) is no longer comparable:** a commit now returns when sending starts, not when it ends. It reads 4-26 ms;
  the wait for the beat (up to 17 ms) and the sending (12.7 ms) come on top.
- Not checked: calls, the camera's preview, power use, long use, system suspend.

Rollback: `scripts/vortex-flash-boot.sh k187.img k187.sha256` from the image folder.
