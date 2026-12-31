# The outer display and the side keys with the lid closed

Owner, 2026-12-30: a bump in a pocket must not change the ringer or the volume; the outer display should show what plays with its picture,
and serve as a viewfinder. One card at a time, from the first that has something to say: a call, an alarm or timer, **the
camera**, an emergency alert, **what plays**, missed calls and messages, the clock. A new message or missed call is told before what plays, for the 10 s it
lights the display; after that, it is a mark beside the picture.

| Playing | Paused | No picture | Camera | Photo taken | No camera |
|---|---|---|---|---|---|
| ![Playing](m20-lid-closed.png) | ![Paused](m21-lid-closed-paused.png) | ![No picture](m58-lid-closed-no-picture.png) | ![Camera](1314-outer-camera.png) | ![Saved](1315-outer-camera-saved.png) | ![Unavailable](1316-outer-camera-unavailable.png) |

(In each capture the outer display is the picture on the right.)

## The side keys, lid closed

| | Nothing plays | Music or Radio plays, or was paused by the ringer key | Camera shown | A call or an alarm rings | In a call |
|---|---|---|---|---|---|
| Volume, short | nothing | upper key: louder, lower key: quieter | nothing | silences it | nothing |
| Volume, held | nothing | upper key: next, lower key: previous | nothing | silences it | nothing |
| Ringer key | nothing | pause, play | takes the photo | silences it | nothing |
| Camera key | shows the camera | shows the camera | puts it away | nothing | nothing |

The volume keys change places with the lid closed (owner, 2026-12-30), as the phone is then held the other way up: the open phone's Down is the upper key.
A press on a dark outer display lights it and does nothing else (owner, 2026-12-30), unless a call or an alarm rings: that it silences. No key clicks. A key pressed before the lid moves does nothing after it. After a pause with the ringer key, the same key
goes on until the lid is opened; a pause made with the lid open is not undone by it. The decisions are `apps_closed_press()` and `apps_closed_volume()` in
`build/gui/apps.c`; press and hold are told apart by `struct hold_key` in `build/gui/shell.c`, which the headset's button uses too.

A short press shows the new volume over the foot of the display for 3 s: a speaker, the step (0 to 15) and as many segments (`outer_volume()`; owner, 2026-12-30). Only
while something plays, as only then the keys change it. ![](m60-lid-closed-volume.png) ![](m61-lid-closed-volume-off.png)

## What plays

The clock and the battery on top, the picture (64 x 64), the title and the artist; a line longer than the display goes round. For
the Radio: the station and what it says. The same player state as Now playing (`music_outer_draw()`).

## The camera

- The camera key shows the view, mirrored, as one expects of oneself; the photo is not mirrored. A closed lid turns the lens over, so both are turned by half. The ringer key takes it, "Saved" shows for 1.5 s, and the view is back for another.
- It goes away with the camera key, after 30 s without a photo, and for a call or an alarm. "Camera unavailable" shows for 3 s.
- The camera in use goes with the lid (owner, 2026-12-31): opened, the view goes on in the Camera app; closed with the Camera app in front, it goes on here. The camera is
  let go and started again in between. Put away here, or after its 30 s, the Camera app it came from is left too. Opened while an alarm, the timer or an
  emergency alert is up, that stays in front; a Camera app under it is shown when it closes. With a phone lock set, the Camera app comes after the unlock.
- It works with the phone locked, and shows no stored photo.
- The same owner, session and store as the Camera app (`build/gui/camera.c`); only one of the two is ever open.

## The refresh rate

The outer panel takes a picture over a slow serial line. Two changes:

- **Only the changed rectangle is sent** (`native_drm_changed()`, `FB_DAMAGE_CLIPS`), and nothing when nothing changed. A line of moving text is an eighth of the display.
- **A faster line**, kernel #190: 13 MHz instead of 1.44 MHz (`spi-max-frequency` in `vortex-v3.dts`; the controller divides 26 MHz by an even number, so
  1.6 MHz asked was 1.44 given). A whole picture takes 18 ms (measured on the phone) instead of 182 ms (calculated).

## Tests

`tests/test_outer_keys.py` (the keys, the camera, the changed rectangle), `tests/test_camera_isp.py` (the turned photo), `tools/ux/music/test_gui.py` (the keys while something plays, the card). On the phone, 2026-12-30: STATUS.
