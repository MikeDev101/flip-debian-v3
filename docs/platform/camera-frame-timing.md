# Camera preview timing

## Measuring

`tools/acceptance/camera-fps.c` is a bounded developer probe: it receives the real preview protocol and ACKs at once,
never sends a shutter, reads pixel contents or keeps an image, measures startup and inter-frame intervals, then closes
and waits for its child. This isolates the producer from LVGL and rendering. Its host fixture checks a known 10 fps
cadence, a malformed protocol, argument bounds and cleanup.

`FLIP_CAMERA_TIMING=1` writes a bounded summary and FPS-policy records to the private vendor logger; normal operation
makes no timing calls and writes none of these logs. The fixed-range and null-settings flags exist for development
comparisons only; nothing in the product sets them.

## The pipeline

The stock preview template asks for 5-30 fps; the advertised ranges are 15/15, 15/20, 20/20, 5/30 and 30/30. The
stock camera app uses a repeating 320x240 photo preview with the unmodified template
([camera-stock-preview-policy.md](camera-stock-preview-policy.md)), and so does this port: raising the lower bound
would change low-light exposure.

Throughput comes from keeping the sensor pipeline full instead: up to three requests in flight (the HAL advertises at
most 3 buffers, and the adapter never exceeds that). The three preview buffers are recycled on asynchronous HAL
completion. Frames go to the display in increasing sequence, and old completed frames are dropped while the GUI still
holds one; shared pixels never change before their ACK, while the separate YUV buffers keep the sensor busy. At most
three completions are processed before commands are checked, so a fast producer cannot starve Back or the shutter. A
missing GUI ACK times out after 5 s. A shutter drains outstanding previews before the still request, then restarts
preview. Buffers, fences and cloned settings stay owned through HAL close. No extra resident process or image pool.

Measured on the phone, the same dim scene:

| Mode | Frame rate | Median / p95 interval | First frame |
|---|---|---|---|
| One request in flight | 2.5 fps | 391 / 392-454 ms | 1.25-1.54 s |
| One request, fixed 15/15 (diagnostic) | 3.5 fps | | |
| One request, fixed 30/30 (diagnostic) | 5.9 fps | | |
| Three requests in flight (the product) | 7.7 fps | 130 / 133 ms | 1.26 s |
| Camera page with its widgets | 7.4 fps | | 1.27 s |

With one request, 18 requests spent about 6.6 s waiting for HAL results, 0.35 s submitting, 0.13 s converting and
0.002 s waiting for ACKs: the time is the HAL's. These are producer numbers, not bright-scene or panning quality.

## Saving: outcomes and faults

The storage helper separates a failure before publication from a failure of the final directory sync after it
([camera.md](camera.md)), and the producer keeps that boundary: 0 means durable; EINPROGRESS means the photo exists but
its durability is unconfirmed; ENOSPC means storage full and nothing published. The GUI shows "Photo not confirmed" for
the uncertain case and never retries by itself, and "Storage full" separately. A later HAL unlock failure cannot turn a
durably published photo into a failure. If the returned buffer or fence is unsettled, its allocation and request
metadata stay owned through HAL close; a settled store failure leaves preview running. Close, SIGTERM and a peer
disconnect after an admitted shutter wait for its outcome before exiting.

## Tests

- `test_camera_pipeline.py` runs the real producer loop and callback receiver against an asynchronous simulated HAL
  under ASan/UBSan: queue bounds, single-request mode, out-of-order and duplicate callbacks, release fences,
  submit and result failures, invalid depth and HAL limits, disconnect, termination, ACK timeout, the shutter and drain
  cases, and the save outcomes above (unconfirmed publication, full store, unlock failure after publication, an unready
  JPEG release fence). Deliberately reintroduced defects (dropping the shutter on stop or Close, overwriting an
  unacknowledged frame, a single-buffer default, each save-outcome defect) fail it.
- On the phone: an unacknowledged frame held stable; consecutive real JPEG saves (1200x1600, private 0600); Close and
  SIGTERM during a pending shot (the real producer under its owner saved its JPEG); startup cancel; disconnect;
  malformed commands; exclusive access; invalid and read-only shared memory; the Camera widgets with a photo completed
  after Back and descriptors cleaned up; the outcome record recovered with no implicit retry (also under qemu).
- Simulated only: a full or interrupted file system.
