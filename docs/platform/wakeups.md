# Timed wakeups and standby

Budget: fewer than 5 wakeups/s with the screen off, standby drain at most 1 %/h. This lists every place in our code
that wakes on a timer rather than an event. Vendor daemons (ccci_mdinit, the IMS stack, Wi-Fi and Bluetooth firmware
helpers) can only be measured on the phone.

| Component | Idle behaviour | Rate when idle |
|---|---|---|
| flip-ui main loop (`build/gui/main.c`) | Waits on events with both displays off; the outer clock has its own deadline ([gui-wake-sources.md](gui-wake-sources.md)). The shared LVGL animation timer pauses with the inner display, including animations added while it is off | 0 with both displays dark (measured in an isolated replay on the phone) |
| flip-rild serve loop | Poll timeout at the next deadline: stock's storage check every 30 s of awake time (SMS memory, [storage recovery](../messages/sms-memory-recovery.md); CLOCK_MONOTONIC, so none in suspend); 2 s while a call is active; exact deadlines for policy retries | 1 / 30 s awake, 0 in suspend |
| stock `thermal` (modem RF temperature, [design](thermal-charging.md#modem-rf-temperature)) | One `THERMAL` query to the RIL about every 10 s (5 s `select` on the reply, then `sleep(5)`); each adds the RIL's handling and one `AT+ETHERMAL` exchange over CMUX. CLOCK_MONOTONIC: nothing in suspend | Measured awake with the screen on: 0.6 context switches/s for `thermal`, plus an unseparated RIL/CMUX share. Screen off and suspended: not measured |
| flip-battery-guard | `epoll_wait` until a real deadline; `EPOLLWAKEUP` only while handling | 0 |
| flip-ims-watch | `poll(..., -1)` unless a fallback or retry deadline is armed | 0 |
| android-shim | `poll(..., -1)` unless a service restart or stop deadline is armed; one wake per vendor log record it receives (records below its level are not sent) | 0 timers |
| flip-suspendd | Blocks on an inotify watch while disabled or inhibited; with suspend enabled, waits in `wakeup_count` and gives wake handlers 3 s after an attempt | 0 policy timers |
| flip-ims supervisor | a bounded startup handshake; the resident part is flip-ims-watch | 0 |
| one-shot helpers (flip-wifi, flip-bt, flip-modem, flip-carrier waits) | 1 s retry loops only while starting something | 0 at idle |
| flip-deadman (development phones only) | `sleep 60` loop; a battery line every 10 min; reboots when the host heartbeat stops | 1 / 60 s |
| kernel `rpmb_open` (Trustonic driver, not our code) | `msleep(10)` loop in `request_send` until the TEE registry daemon connects (`admin.c:229-241`); `flip-tee` runs the stock daemon | about 63/s without the daemon |

The GUI learns Wi-Fi link changes from kernel link notifications on its poll loop (no periodic `wpa_cli` child): on the
phone the status bar dropped Wi-Fi within 12 ms of a disconnect and showed it within 11 ms of carrier. Battery changes
arrive as `NETLINK_KOBJECT_UEVENT` events (group 1), delivered to a native listener on this kernel.

## Suspend

Standby at 1 %/h needs suspend: without it the CPU idles but never suspends. flip-suspendd suspends by default, except
on a development phone (`/state/devmode`: a suspended phone drops the USB network its host works through), where
`/etc/flip/autosuspend` turns it on for tests. Measured on USB with the lid closed: the CPUs never stop their tick
(TIMER and SCHED softirqs about 1,300/s; rcu_preempt, migration, the schedutil governor and kworkers: kernel threads
only), about 1,100 timer interrupts a second, and no wake lock but the GUI's while the screen is on.

While the cable is in, the kernel never ends a wakeup event: a read of `/sys/power/wakeup_count` blocks, as root too,
even with the USB data link down (`usb_gadget/g1/UDC` emptied). The cable still powers the phone and the kernel holds a
USB (`[MUSB] lock`) or charger (`charger suspend wakelock`) wakeup source; without debugfs it does not say which. Stock
runs the same kernel, so a Flip 2 on a cable does not suspend either. Suspend, a timer's and an alarm's wake from it,
and standby drain can therefore be proven only unplugged, by a person: set `/etc/flip/autosuspend` (or use a phone
without devmode), unplug, wait past a timer's end, plug in, and read `suspend_stats/success` and the timer's store.
Not yet done.

To measure the rest: `/proc/interrupts` and `/proc/timer_list` deltas over 10 screen-off minutes, with and without
suspend, and battery percent per hour over a night.

An awake sample (USB connected, Terminal open, inner display lit): 3.1 % CPU busy over 5 s (load average near 20 from
vendor kernel threads in uninterruptible wait), 110.8 MiB in use (`MemTotal - MemAvailable`).
