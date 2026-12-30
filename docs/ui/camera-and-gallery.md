# Camera and photo Gallery

A full-screen still-photo viewfinder, private 2 MP capture, a thumbnail Gallery and a photo viewer with previous and
next, verified on the phone. Not done: picture quality in real scenes (the dim test scene comes out nearly black),
zoom while shooting, video recording, the shutter sound, and broader album browsing. Native camera pipeline:
[platform/camera.md](../platform/camera.md).

| Camera | Captured photos | Photo viewer |
| --- | --- | --- |
| ![Synthetic portrait preview](40-camera.png) | ![Synthetic Gallery](41-gallery.png) | ![Synthetic photo](42-gallery-photo.png) |

The previews use synthetic pixels. Raw photographs from the phone stay private and are not committed.

## Camera

- Menu › Camera or the camera key opens the viewfinder. It uses the whole 240 x 320 panel without scaling the
  portrait frame: no title or status bar, white softkeys over a shaded lower edge (the shell's full-screen page).
- OK or the camera key takes one still; presses while a shot is in progress cannot start another.
- Left opens the last photo taken in this Camera session in the viewer, with previous and next; before a shot, or if
  that file was removed, it opens the grid. Pressed during a save, it waits for the result first.
- Right or Back closes Camera; End returns Home.
- Hiding Camera, closing the lid, a call or leaving the app stops the native session; returning to Camera (or
  opening the lid with Camera in front) resumes it. With the lid closed the camera key shows the camera on the outer display ([outer-display.md](outer-display.md)).
- Without a key press for 2 minutes the camera is released and the previous page returns. Any key resets the timer;
  a hidden Camera has none; a save in progress completes first. Stock keeps the camera open and the screen on
  without limit (below); the 2-minute release is a deliberate difference that bounds idle battery use.
- A native failure shows a short unavailable state and Retry.

### A shot is never dropped

| At the key press | While it is saved | Outcome |
| --- | --- | --- |
| ![Dark moment with the loader](151-camera-shutter.png) | ![Held view with the loader](146-camera-saving.png) | ![Saved](148-camera-saved.png) |

| Light theme, saving | The save failed | Outcome unknown |
| --- | --- | --- |
| ![Light theme](147-camera-saving-light.png) | ![Photo not saved](149-camera-photo-not-saved.png) | ![Photo not confirmed](150-camera-photo-not-confirmed.png) |

- OK or the camera key: the view goes dark for 120 ms and the shared loader starts in the same key handler, before
  anything is heard from the camera; the captured view is then held (later frames are acknowledged but not drawn)
  until the outcome. "Saved" is shown only when the owner process reports the durable save.
- Back, End, a covering page, closing the lid, an incoming call or the page being destroyed while a shot is saved do
  not stop it: the preview ends, the connection to the owner stays, no new camera is started over it, and the
  outcome is shown exactly once on whatever screen is up (with the lid closed: when it opens). Returning to Camera
  meanwhile shows the loader and gets a fresh session once the shot is settled.
- Outcomes: "Saved"; "Photo not saved" (the save failed); "Storage full"; "Photo not confirmed" (the camera process
  ended or did not answer in 10 s, or the final directory sync was not confirmed: the photo may exist, is kept, and is
  never retried automatically). A later camera cleanup error does not revoke a successful save.
- Bounds: the owner settles a shot within 10 s; the screen waits at most 12 s for an owner that says nothing.
- If the interface itself dies during a shot, the owner finishes it and leaves `/run/flip-camera.result`; the next
  interface shows that outcome once (at start and when Camera opens).
- In the captures the synthetic picture is recoloured for the two saving states, because its centre has exactly the
  loader's colour. On a real photo the thin loader can be hard to see over a bright or blue subject; the dark moment
  is the feedback that does not depend on the picture.

![Storage full](155-camera-storage-full.png)

| Unavailable / retry | Empty collection |
| --- | --- |
| ![Camera unavailable](43-camera-unavailable.png) | ![No photos](44-gallery-empty.png) |

### Process and storage

The native C owner starts the stock allocator and power processes when needed and stops only the children it owns.
Startup, shutdown and capture waits are bounded. Shared frames cannot be overwritten until acknowledged; no resident
interpreter or periodic poll is added. Photos are private 0600 files, published atomically without overwriting an
existing file, with file and directory sync. File names are UTC and shown in the local zone; the stock JPEG's EXIF
uses the configured local time zone.

Active camera helpers total about 46 MiB PSS; after they close, used memory returns to about 108 MiB, within the
160 MiB idle ceiling (measured awake on USB).

### Tests

- `tests/test_camera_owner.py` (the owner process) and `tools/ui-camera-save-test.sh` (the real ARM page under qemu
  with the real owner and a delayed stand-in producer: Back, cover, lid, call, failure, producer death, a stopped
  owner, a busy screen, idle, recovery; descriptors, timers and processes counted); single-rule mutations of both
  are caught.
- On the phone: launch from the Menu and the camera key, live frames, shutter, the queued Gallery, local photo dates,
  open, zoom and fit, Back, End, lid close and open, Retry after the owner was killed, cleanup (no camera helper or
  wake lock left; LTE and IMS stay registered). The interruption matrix (Back, cover, lid, call, death, timeout, idle,
  recovery) passes on the phone with a delayed stand-in producer; with the real camera, a photo taken just before
  Back is saved, repeated real JPEGs are saved, and a termination sent to the real producer is handled. Through real
  widgets: 30 frames at 7.44 fps, first frame after 1.27 s. Journey `camera_power_cut` passes on the phone: a kernel reset while a photo is saved leaves every earlier photo
  unchanged and at most one new, whole JPEG.
- Not measured: the physical key-to-panel latency of the dark moment (the key handler itself takes under 1 ms).
  Timing and software limits: [platform/camera-frame-timing.md](../platform/camera-frame-timing.md).

### What stock's camera does (TctCamera.apk, read offline)

| Item | Stock | Here |
|---|---|---|
| Shutter sound | A `SoundPool` loads `/system/product/media/audio/ui/camera_click.ogg` ("loadShutterClickSound"; the file sits in the product partition beside `VideoRecord.ogg` and `VideoStop.ogg`) and plays it at full relative volume on the legacy **system** stream (type 1), so it follows the system volume and is silent when that is. No `MediaActionSound`. Where in the capture sequence it plays was not traced. | not built |
| Screen and idle | `CameraActivity` sets `FLAG_KEEP_SCREEN_ON`; no idle-exit timer was found in the classes read (the only countdown is a 2 s UI timer) | released after 2 minutes without a key |
| Zoom | Digital zoom by crop region on preview and still, from 1.0 to the HAL's maximum (default 4.0) in 0.3 steps. In: `*` (on release) or Volume Up (on press); out: `#` (on release) or Volume Down (on press). A zoom slider appears with the first press and hides 2 s later. (`PhotoUI` `mZoomInKeyClickListener` / `mZoomOutKeyClickListener`, `timerDownCount`.) D-pad Up/Down go to the mode manager (not followed). With a review picture showing (capture for another app), key 2 confirms and key 1 retakes. | not built |
| Capture key | D-pad centre (key code 0x17) in the photo and video modules | OK and the camera key |
| Low storage | Capture refused below **50 MiB** free (`0x3200000`); a 300 MiB threshold exists for one mode when a production flag is off (probably video; not followed) | "Storage full" when the save fails |
| Video | `MediaRecorder` from a `CamcorderProfile`; preview and record request with frame-rate range 10-30 | not built |
| Still | JPEG 1600 x 1200, orientation constant 90, auto-flash exposure mode requested | the same stock pipeline, 2 MP |
| Face detection | Simple face detection requested in preview | not used |

Whether the phone has a flash LED is not established ([platform/camera-stock-preview-policy.md](../platform/camera-stock-preview-policy.md)).

## Gallery

The Camera collection, newest first, in a three-column thumbnail grid ([gallery-grid.md](gallery-grid.md)), with local
12/24-hour dates and a position count. The D-pad moves by tile or row; three whole rows stay visible; opening a photo
and coming back keeps the selection and scroll position.

- OK opens a photo; in the viewer OK toggles Zoom and Fit and the D-pad pans; Left and Right move to the previous
  and next photo ([media-navigation.md](media-navigation.md)). Back returns to the collection.
- Options on a photo: Share, Details, Set wallpaper, Set as contact photo, Mark or Remove as favourite, View
  favourites, Delete; Select mode (Select all, Share, Delete). Share, Details and Delete are the same file actions as
  Files ([contacts-and-files.md](contacts-and-files.md#file-actions)). The delete question names the photo by its
  date, as the grid caption does; after a delete the grid reloads through its folder watch and the neighbouring photo
  is selected. The viewer closes only when the deletion actually succeeded.
- On the phone: journeys `gallery` (a photo taken with the camera: viewer, Details, favourites, Delete with Cancel
  first) and `gallery_select_all`.

| Scrolled grid | Missing thumbnail | Display spacing | Sound spacing |
|---|---|---|---|
| ![Scrolled Gallery](45-gallery-scroll.png) | ![Placeholder tile](46-gallery-unavailable-thumb.png) | ![Display](47-settings-display.png) | ![Sound](48-settings-sound.png) |
