# Stock camera app: preview frame-rate and request policy

What the stock app asks the camera for in preview, traced read-only. The firmware advertises the ranges 15/15,
15/20, 20/20, 5/30, 30/30 and the preview template carries 5/30.

**Source.** `stock/system/system.img` → `/system/priv-app/TctCamera/TctCamera.apk` (sha256 `af9c7255469ecb25…`,
package `com.tcl.camera`; there is no "FPCamera" in this image, `TctCamera` is the only camera app), decompiled
with apktool to smali in a scratch directory. Nothing was run. Proprietary code is not copied here: class and
method names, constants and call order only. Marked **[traced]** = read in the smali; **[general]** = how the
Android camera framework behaves, not read from this firmware's `cameraserver`; **[inference]** = a reading
of the measurements.

## What the app does

| Point | Finding | Where |
|---|---|---|
| API | **camera2** throughout (`CameraDevice`, `CameraCaptureSession`, `CaptureRequest`); no `android.hardware.Camera`, so no `setPreviewFpsRange` / `setPreviewFrameRate` anywhere **[traced]** | `com.tcl.camera.device.camera.*`; no camera1 class in the dex |
| Session | one regular session (operating mode 0) through `SessionConfiguration`, with the preview request as session parameters; outputs: the preview surface and one JPEG `ImageReader` **[traced]** | `CameraDeviceImpl.createCaptureSession`, `AutoPhotoModule` |
| Preview size | 320 x 240 **[traced]** (`mPreviewSize = new Size(0x140, 0xf0)`) — the same stream we use | `AutoPhotoModule.<init>` |
| Still size | JPEG 1600 x 1200, `ImageReader.newInstance(1600, 1200, JPEG, 2)` **[traced]** | `AutoPhotoModule.initImagerReader` |
| Preview request | `createCaptureRequest(TEMPLATE_PREVIEW = 1)`, then only: `STATISTICS_FACE_DETECT_MODE = 1`, `CONTROL_AF_TRIGGER = 0`, `CONTROL_MODE = 1` (auto), `CONTROL_AF_MODE = 4` (continuous picture), `SCALER_CROP_REGION` (zoom) **[traced]** | `getPreviewBuilder`, `initializePreviewConfiguration`, `applyCommonSettings` |
| Preview frame rate | **never set in photo mode**: `CONTROL_AE_TARGET_FPS_RANGE` does not occur in `AutoPhotoModule`. The app takes whatever the HAL's preview template holds, i.e. 5/30 **[traced]** | whole class |
| How preview runs | `setRepeatingRequest(previewRequest, callback)`; again on every zoom step **[traced]** | `AutoPhotoModule` (two call sites), `CameraCaptureSessionProxy` |
| Still capture | `createCaptureRequest(TEMPLATE_STILL_CAPTURE = 2)`, target the JPEG reader, `CONTROL_AF_MODE = 4`, `CONTROL_AE_MODE = 2` (on, auto flash), `JPEG_ORIENTATION = 90` (constant), `SCALER_CROP_REGION`; no JPEG quality set (template value) **[traced]** | `AutoPhotoModule`, capture path |
| Video | the only place a range is set: `CONTROL_AE_TARGET_FPS_RANGE = [10, 30]` **[traced]**. 10/30 is **not** among the advertised ranges; what the HAL does with it is unknown (clamp, ignore or nearest) **[to measure]** | `AutoVideoModule.applyCommonSettings` |
| Zoom | digital, 1.0 to `SCALER_AVAILABLE_MAX_DIGITAL_ZOOM` (field default 4.0), in steps of 0.3, by crop region on both preview and still **[traced]** | `ui.zoom.ZoomManager`, `AutoPhotoModule` |

## What that means for this port's preview

1. **Stock does not choose a preview frame rate.** With 5/30 the HAL's auto-exposure may lengthen exposure
   down to 5 frames per second in a dim scene. Stock's own preview would be slow in the dark too; there is no
   stock value to copy that would make a dim preview smooth. Raising the lower bound (15/20, 20/20, 30/30, all
   advertised) trades brightness for motion and is a product choice, not "what stock does". Stock video's
   10/30 shows the vendor was willing to bound it for motion, but that value is not in the advertised list.
2. **The difference that is stock policy is the repeating request.** The framework keeps capture requests
   queued to the HAL for a repeating request (as many as the stream's buffers and the pipeline allow), so a
   result arrives every sensor frame **[general]**. Our producer submits one request with one buffer and waits
   for its result before the next. A request submitted alone needs at least the frame it is applied to plus
   the frame that delivers it.
3. **The numbers fit a pipeline cost** **[inference]**. Measured one request at a time
   ([camera-frame-timing.md](camera-frame-timing.md)): template 5/30 in a dim scene 391 ms per frame; cloned fixed
   15/15: 275 ms; fixed 30/30: 169 ms. A straight line through the two fixed-rate points,
   `latency ≈ 63 ms + 3.2 × frame period` (30 fps: 63 + 3.2 × 33.3 = 169; 15 fps: 63 + 3.2 × 66.7 = 276), says a
   lone request costs about three sensor frames plus roughly 60 ms of fixed work (submission about 20 ms and
   conversion about 9 ms per frame are measured; the rest is unattributed). On that line the 391 ms baseline gives a
   frame period of about 103 ms: the sensor ran at about 10 fps in the dim scene under 5/30, not at the 5 fps floor.
   So keeping requests in flight, as stock's repeating request does, should gain several times without touching the
   vendor template. With three in flight (the most the HAL's buffers allow) the same dim scene measures 7.7 fps.
4. Face detection (simple mode) is on in stock preview and continuous-picture AF is requested; this sensor is
   fixed focus, so AF mode should be inert, and face detection costs time we do not need. Not required for
   parity of the picture.
5. Stock's still request asks for auto flash (`AE_MODE = 2`). Whether the handset has a flash LED is answered by
   the static key `android.flash.info.available`.

## Not established here
- How this firmware's `cameraserver` schedules a repeating request (queue depth, buffer count): standard
  framework behaviour assumed, not read from `libcameraservice.so`.
- What the HAL's auto-exposure really does between 5 and 30 fps, and its reaction to the unlisted 10/30.
- Vendor tags: the app constructs no `CaptureRequest.Key`, `CaptureResult.Key` or `CameraCharacteristics.Key`
  of its own anywhere in the dex and holds no `com.mediatek`/vendor key string (swept over all 1741 classes;
  15 reference `CaptureRequest`). So it sets standard keys only. Keys the HAL adds by itself are not visible
  from the app.
