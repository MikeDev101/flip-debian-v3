# Shared loading indicator

`page_loading` draws one thin indicator for the whole interface: 28 px, a 2 px blue 72-degree dash rotating at
constant speed. The busy overlay and Camera use it. The voice-note screen's 3 px arc is a static microphone glyph, not
a loader.

![Rendered motion with synthetic state](loading-motion.gif)

`page_loading_active` stops the animation while the indicator is hidden. Camera stops it when a frame arrives, when the
camera is unavailable, and when it is hidden or interrupted; deleting the parent releases it. The busy overlay deletes
its indicator on completion. No daemon or wakeup timer is added outside the interface's loop.

## Screen off

The shared animation engine pauses as soon as the main display is blanked. LVGL can restart its timer when an
animation is added, so the central callback also holds new animations while blanked. Waking resumes active
animations; with none, it stays paused. Ordinary timers and outer-display updates are unaffected. This uses LVGL's
public manual-refresh entry; there is no per-app timer or loader registry. It removes the animation timer the ARM
fixture showed running while blank; it is not a measured standby-drain or whole-system wakeup figure.

## Tests and captures

- The ARM fixture checks rotation, size, width, pause and resume, deletion and camera interruption; it passes under
  qemu and on the phone. `tools/ui-loading-test.sh` checks existing and new animations while blanked, ordinary
  timers, waking with and without an active animation, destruction while paused, normal motion and Camera
  interruption; seven deliberate regressions fail it.
- `tools/ui-loading-motion.py` records real ARM-rendered frames with synthetic inputs. The pending states in the
  captures are held by the fixture; they say nothing about camera startup speed.
- Captures: [busy](126-loading-overlay.png), [Camera](127-camera-loading.png),
  [busy dark](128-loading-overlay-dark.png), [Camera dark](129-camera-loading-dark.png). Phone frames with the same
  fixture: busy,
  Camera,
  busy dark,
  Camera dark.
- Not covered: the animation pause with the physical display off on the phone.
