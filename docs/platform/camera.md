# Camera on Debian

The phone's own MediaTek camera provider runs under Debian, driven by a native session owner; no Android OS, Java
camera app or resident camera service is involved. The keypad Camera and Gallery built on it are described in
[camera and Gallery](../ui/camera-and-gallery.md); preview timing in [camera-frame-timing.md](camera-frame-timing.md)
and the stock preview policy in [camera-stock-preview-policy.md](camera-stock-preview-policy.md).

## The device

The provider enumerates one device, `device@3.6/internal/0`, through `getCameraDeviceManager`; the driver identifies
the sensor as GC02M1. Its standard metadata (107 entries, 11184 bytes): pixel array 1600x1200, orientation 90°; JPEG
(format 33) at 1600x1200, 1280x720, 640x480, 320x240; YUV420 (format 35) from 320x240 up to 1600x1200; also
implementation-defined (34) and YV12; hardware level LIMITED (0). The JPEG maximum is 2880000 bytes; 10 partial
results per capture.

## Runtime

- `tools/extract-stock-camera.py` reads the stock vendor and system images and extracts the provider, MediaTek's
  dynamically loaded camera modules, every shipped sensor-tuning variant, the gralloc allocator and mapper, and the
  MediaTek power and performance services the HAL waits for, with their XML tables; it checks the ELF dependency
  closure (215 libraries). Proprietary files stay in the ignored `build/android-rt`. The stock tz database
  (`/apex/com.android.tzdata/etc/tz/tzdata`) is included because bionic needs it.
- The stock allocator registers with the service manager through the
  [manager-scoped permission adapter](hardware-service-permissions.md); without it, registration fails outside
  Android's SELinux policy ("Unknown class hwservice_manager"). No global SELinux change is made.
- `tools/build-stock-camera.sh` links the native C code and a C++ callback adapter against the phone's bionic and
  libc++ runtime (host libc++ 21 headers with ABI 1; only stock runtime files ship). Static assertions hold the stock
  layouts traced from this firmware's HIDL/native converters: the 96-byte callback block, 8-byte shared pointer,
  Stream/StreamConfiguration/HalStream 56/24/48 bytes, StreamBuffer 64, CaptureRequest 96, CaptureResult 104,
  AHardwareBuffer description 40 and planes 52.
- Camera libraries are loaded only while a session runs: no resident process or idle mapping.

## Pipeline

- **Streams.** A 320x240 YUV420 preview stream, requested explicitly as BT.601 full-range/JFIF; the HAL asks for 3
  buffers (producer usage 131123), allocated through the stock AHardwareBuffer API (stride 320; Y pixel stride 1,
  interleaved Cb/Cr pixel stride 2). For a still, a 1600x1200 BLOB/JPEG stream is added with the stock JPEG/JFIF
  dataspace 0x08c20000 (without it the pipeline rejects the still request). Preview settings go with every request.
- **Stills.** The still-template metadata is cloned with extra capacity, orientation 90° from the sensor
  characteristics and quality 90. The HAL rotates the JPEG itself (it decodes as 1200x1600); the result is checked for
  a valid camera3 JPEG footer, SOI/EOI and size bounds.
- **Preview frames.** `flip-camera-pixels.c` converts separate or interleaved planes, using their real pixel and row
  strides, to clockwise-rotated 240x320 XRGB8888, validating dimensions, plane extents and output capacity first.
- **Fences.** Preview and still results lend a release-fence descriptor. One shared helper copies it (retrying EINTR)
  and settles it before CPU access; a failed copy is kept distinct from "no fence" and fails before access, keeping
  the buffer and metadata until HAL close. CPU-unlock fences are settled the same way before reuse
  (`AHardwareBuffer_unlock` at 0x3bd4 takes the asynchronous GraphicBuffer path when an output fence pointer is
  given): a 3 s absolute deadline across interruptions, and readiness combined with POLLERR/POLLNVAL/POLLHUP fails
  closed. Borrowed descriptors are never closed; only the owned copy is.
- **Bad preview buffers.** The stock converter `convertToHidlStreamBuffer` at 0x19078 copies the native status from
  +0x14 to HIDL +0x20 (instructions 0x190c8/0x190ca) unnormalised. Only the known ERROR status 1 is recoverable, after
  its fence settles, and its pixels are never mapped; a good completion resets the count; three errors in a row stop
  the session (a policy of this port, not a stock threshold). An unknown status or a lost fence stops at once, with
  the pools kept until HAL close. For an admitted still, error preview buffers are drained without resubmission and
  then the still is taken; Close or TERM during the drain does not abandon it.

## Saving a photo

`flip-camera-store.c` writes a randomly named private 0600 file inside the destination directory, completes
interrupted and short writes, fsyncs the file, publishes with `renameat2(RENAME_NOREPLACE)` and fsyncs the directory.
Existing files, directories and links are never replaced and no partial file is ever visible. The parent must exist
and its final component cannot be a link. If the directory fsync fails after publication the result is a distinct
"uncertain" outcome: the complete file is kept and is not retried automatically. File names use UTC with a Z suffix;
the owner passes the configured zone as TZ so the HAL's own time is local too.

## The session owner and its protocol

`flip-camera` (build/tools/flip-camera.c) is a static native owner, started by the GUI when the Camera opens:
- It validates the control socket and the exact writable, size-sealed shared buffer before starting any hardware
  service (a short or write-sealed buffer is refused with EINVAL without starting the camera).
- It starts the two stock support services (allocator, power) only when absent; only trusted system uids may supply
  one already running, and only services it started are stopped. A lock refuses a second owner (EBUSY).
- Readiness has a 20 s deadline; shutdown gives the camera 7 s and the support services 2 s before forced cleanup.
  Signals, child exits and control use signalfd and poll, with no polling timer; a parent-death signal covers loss of
  the GUI. A SIGTERM during startup is a cancel, not a hardware failure. Native logs go to /dev/null; HAL diagnostics
  go to the bounded vendor logger.
- `flip-camera-protocol.h`: fixed SOCK_SEQPACKET messages and one sealed 307200-byte shared memfd. The producer writes
  a portrait frame, announces its sequence and waits for the matching ACK before touching that frame again. Shutter
  saves one JPEG atomically, reports the result and resumes preview. Duplicate shutter ids, malformed packets
  (EPROTO), wrong buffer sizes or seals and the wrong socket type are refused. Buffers of an incomplete request stay
  owned through session close.

The GUI's poll loop takes bounded descriptor watches and child-exit callbacks: SIGCHLD writes to a nonblocking pipe,
the main thread reaps only registered pids, and watch generations keep stale readiness from reaching a replaced
callback (`tests/gui_events_device.c`, under qemu and on the phone).

CPU limits: USB debug traffic (SSH keepalives included) renews the kernel's USB boost (`cpu_ctrl [6] (1500000)`,
kicker 6 CPU_KIR_USB, `drivers/misc/mediatek/usb_boost/v1/usb_boost_plat.c`), which raises the CPU minimum while
connected and releases by itself without traffic (minimum 299 MHz). The camera never overwrites global CPU limits; it
releases only its own requests.

## Tests and tools

- Host: storage faults (ENOSPC, file and directory sync errors, EINTR, short writes), 24 concurrent writers of one
  name, modes, no-overwrite and link handling; pixel conversion (padding, chroma order, interleaved planes, short
  buffers, bad strides); an asynchronous-HAL fixture (EMFILE on fence copies, EINTR, premature JPEG read or free,
  delayed and unsignalled unlock fences, error preview buffers singly, in bursts and persistently, unknown status,
  every drain path), under ASan/UBSan; deliberate mutations fail it.
- On the phone: `tests/camera_ipc_device.c` drives the real adapter (`tools/flip run verify-camera-ipc`, nothing
  installed; `FLIP_CAMERA_USE_OWNER=PATH` runs it through an owner): an unacknowledged frame stays byte-identical for
  200 ms, a JPEG is saved 0600, the next preview arrives, Close exits 0; peer disconnect, SIGTERM, cancel before READY,
  a second owner, malformed packets and an abrupt parent exit all end with no camera process or camera wake lock left.
- `tools/camera-probe.sh [1..60] [jpeg]` builds and runs the development probe (`build/tools/flip-camera-probe.c`):
  metadata, session, buffers, frames and stills, keeping 0600 diagnostic images and logs under the ignored
  `build/logs/camera`; it refuses to borrow running support services and waits for owned ones to end.

## What is proven

Verified on the phone: live preview, still capture, saving, the Gallery, Zoom/Fit, Back/End, lid handling and Retry
([camera and Gallery](../ui/camera-and-gallery.md)); native preview starts in about 1.3 s at about 7.7 frames/s with
private framebuffers. Host-injected only: descriptor exhaustion, bad preview buffers, unlock-fence faults. Not done:
picture quality in dim light, video recording, zoom while shooting.
