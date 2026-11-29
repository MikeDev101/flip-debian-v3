# datausage: mobile-data accounting

C99, no daemon, no polling. `gcc -std=c99 test_datausage.c datausage.c && ./a.out` (22 checks).

The caller samples on existing events only: data bearer up/down, network change, Settings › Data usage opened,
shutdown (and an existing local-midnight timer if there is one) with the interface's
`/sys/class/net/<if>/statistics/{rx,tx}_bytes`, its ifindex, `/proc/sys/kernel/random/boot_id`, UTC now and the
current zone offset, under a SIM key that is a **hash** (never IMSI/ICCID).

Handles: interface recreated on reconnect (ifindex), reboot (boot_id), 32-bit counter wrap on armhf, driver resets,
billing day 1–28 at local midnight, travel across zones (same cycle within ±2 days, never rolls back), clock set
back, one WARN (at warn %) and one LIMIT per cycle, previous-cycle total, up to 4 SIM accounts. Store
`/var/lib/flip/data-usage`, atomic 0600. Bytes between the last sample before a boundary and the boundary itself
count in the new cycle (sample at local midnight to avoid it).
