# Factory Wi-Fi calibration and identity

The stock init.wlan_drv.rc loads the WLAN modules after connectivity readiness,
then starts wlan_assistant. Without the assistant the kernel reports "Nvram not
available" and generates a different MAC on each boot.

flip-wifi starts that same native helper before powering on WLAN, waits for
vendor.mtk.nvram.ready=1, and then associates normally. It copies the original
factory calibration into the driver through /dev/wmtWifi. The 1026-byte WIFI
file remains unchanged; the helper supplies its 1024-byte payload using the
stock protocol. No calibration partition or identity file is rewritten.

Wi-Fi and Bluetooth share a serialized connectivity startup. Wi-Fi startup
has its own lock, and lock descriptors do not leak to child daemons. The
assistant uses inotify while Wi-Fi is on and stops when Wi-Fi is off. Measured
PSS 557 KiB and zero voluntary context switches over 5 s idle. Audio remains lazy;
this change starts no media or speech service.

The existing android-shim binary also supplies a one-shot readiness wait:

```
android-shim --wait-property /run/android-props vendor.mtk.nvram.ready 1 8000
```

It observes atomic property-file replacement with inotify, matches the exact
last key/value, and has a bounded deadline. The waiting process is named
flip-prop-wait so service detection cannot confuse it with the property daemon.
There is no new executable or resident polling process. Wi-Fi status output
shows only the connectivity properties.

Verified on the handset: association, factory MAC match, unchanged calibration
checksum, Wi-Fi off/on, helper stop/restart and idle cost. Factory values and
hashes stay private on the device. Three reboots kept the factory MAC and the
calibration checksum. The process stop also handles an atomically replaced
helper executable. Host tests cover the property reader, the service and the wait.

USB traffic keeps the kernel's USB boost CPU floor up while connected
([power-boot-votes.md](power-boot-votes.md)); idle measurements must account for it.
