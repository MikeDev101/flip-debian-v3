# Device permissions

`etc/mdev.conf` is generated from stock's ueventd.rc rules by `tools/platform/privileges/stock-devices.py`
([privileges.md](privileges.md)). Nodes stock never uses but our replacement of a stock component does come first,
from the generator's OURS list, each naming that component: `/dev/vhci` root:bluetooth 0660 for the Bluetooth bridge,
which runs as the stock Bluetooth HAL's user.

The rules matter as soon as anything runs without root. Without them BusyBox mdev gives every node root:root 0660,
including null, zero, full, random, urandom, tty and ptmx, so a non-root daemon (the GNSS daemon as uid 1021, for
example) gets EACCES on `/dev/null`. The rules give those standard nodes 0666 and the GPS and modem UART nodes this
phone's stock numeric identities. The overlay installs the file before `flip-hw` scans devices, and every later scan
uses the same rules; no daemon, timer or interpreter is added. A running mdev daemon keeps the rules it started with,
so a live policy update must restart it (normal boot starts it after the file is installed).

## Checking

Host tests cover the standard nodes, the exact GPS and UART identities, and similar or unrelated names that must not
gain access. The on-phone checker runs the real static BusyBox in a private chroot with synthetic sysfs and device
nodes; it never scans or edits the live `/sys` or `/dev`. Its negative control reproduces the root-only null denial;
the policy then gives null and entropy access to uid 1021 and passes eleven node permission and owner cases. Run it
from a private temporary directory that is removed afterwards (nothing is installed for a test):

```
tools/flip run tools/platform/devices/check-mdev.py
```

A non-root caller gets CANNOT CHECK with exit 99.

Verified on the phone: a live rescan, non-root null and entropy access, and a live add event (null set to 0600, an add
event emitted, mdev restoring 0666; a finally clause restores it on any failure). These checks do not cover a GNSS
fix or emergency location delivery.
