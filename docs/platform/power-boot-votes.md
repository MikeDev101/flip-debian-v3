# Boot votes, USB observer effect and SPM path

Read on the phone without changing any power policy, clock, voltage, firmware, wake lock or suspend setting (screen
on).

KIR_BOOTUP=-1, perfmgr boot_freq=-1/-1 and perfserv_freq=-1/-1: no retained
boot or userspace performance vote. Governor is schedutil; manufacturer range
299000..1495000 kHz. An SSH sample showed min = max = 1495000 and the merged
perfmgr minimum 1500000, but this was not a persistent boot pin.

This MT6739 kernel's usb_boost/v1/usb_boost_plat.c requests minimum 1500000 for
CPU_KIR_USB, with a 5-second hold, and releases that vote with -1/-1. A native
13-second sample with no output and SSH ServerAliveInterval=0 showed the vote
expire after 5 seconds; the minimum stayed 299000 thereafter and the current frequency
was 299000/546000. Network-based sampling can keep this boost alive: ordinary
5-second SSH keepalives are sufficient. Do not treat those samples as unplugged
idle or disable unrelated thermal/performance constraints to force a result.

MT6739 selects spm_v4 in the GPL tree. Its spm_load_firmware_status obtains and
caches MTK_SIP_KERNEL_SPM_FIRMWARE_STATUS through the secure monitor; it does not
load an image from userspace there. Generic rc mentions spm_loader, but the stock
binary is absent. The live vcore initialization/autocalibration is complete and
PCM instruction pointer is nonzero. Public cpuidle counters show rgidle/mcdi use;
these do **not** prove deep SPM state or firmware readiness. The optional mtk_lpm
status filesystem is absent on this build. Suspend statistics are 0 successful /
0 failed because no system suspend was attempted with the screen held on.

No extra loader or daemon is added from a generic rc assumption. Controlled suspend, modem wake, screen-off wakeups,
current and overnight drain are not yet measured ([wakeups.md](wakeups.md)).

Kernel note: usb_boost.c update_time/check_timeout use do_gettimeofday.
A backwards clock jump during an active hold can postpone expiry until a new
USB request refreshes its reference or wall time catches up. Normal5-second
expiry is observed; this edge was not induced on the phone. The right kernel fix is elapsed monotonic/boot time,
not an idle poller.
