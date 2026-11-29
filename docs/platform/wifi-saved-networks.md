# Saved Wi-Fi networks, the password path and the address lifecycle

`flip-wifi` (build/rootfs-overlay/usr/local/sbin/flip-wifi) joins, saves and forgets networks;
`flip-wifi-config` (tools/platform/wifi, installed to /usr/local/sbin) is the only writer of the saved-network store;
`flip-wifi-event` (same place) is the only owner of the address. The phone remembers up to 64 networks.

## Interface

`NAME` is the network's name or, exactly and whatever bytes it contains, `--hex <hex name>` (the form `scan` and
`saved` print). The GUI always uses the hex form.

| Command | Meaning |
|---|---|
| `flip-wifi scan` | Networks in range, strongest first, one line per name: `<dBm>` TAB `<hex name>` TAB `open\|secured` TAB `saved\|new` TAB `connected\|-` TAB `<name for display>`. Read-only: no lock, never touches the supplicant or the power state; if the driver refuses a fresh scan while associating, its last results are used; exit 1 "scan unavailable" if there are none |
| `flip-wifi connect NAME --stdin` | Password as **one line on stdin**; a blank line is an open network. Exit **0** connected and saved; **3** connected, but the saved list could not be confirmed on disk; **1** not connected, saved list unchanged |
| `flip-wifi join NAME` | Connect to a saved network with its key and settings as they are (it moves first in the list); same steps and exit codes. Exit 1 "network is not saved" otherwise |
| `flip-wifi connect SSID PASSWORD` | Older form for scripts: the password is on that command line, but is never passed on |
| `flip-wifi saved` | One line per saved network, most preferred first: `<hex name>` TAB `open\|secured` TAB `<name for display>` |
| `flip-wifi forget NAME` | Remove one saved network; its key is then on no file on disk. Exit 3 when the final directory sync is uncertain |
| `flip-wifi reconnect` | Rejoin the best saved network in range (run at boot when a network is saved); "no saved network in range yet" (exit 1) leaves the supplicant and the address watcher running |
| `flip-wifi status` | Includes `address watcher: running\|failed\|stopped` |

`iw dev wlan0 scan` prints every non-ASCII byte, backslash and edge space of a name as `\xNN`; `scan` decodes them
and gives the real name in hex plus a display form, so a name in any script can be joined.

## How a connection is made

Connect and join are one transaction:
1. `flip-wifi-config candidate SSID` (password from stdin) writes `<store>.candidate`, created 0600: the saved file
   with the new network as its first block (network id 0, highest priority). The saved file is not touched.
2. `wpa_supplicant` starts on the candidate. Success is association **with id 0** (`wpa_cli status`:
   `wpa_state=COMPLETED`, `id=0`): joining an older saved network that happens to be in range does not count. A wrong
   password shows as a 30 s association failure.
3. An IPv4 lease is obtained (45 s deadline). Only then is the candidate published, so a network that never worked is
   never saved. The supplicant's candidate path stays as a second name of the saved file (same inode, 0600), so the
   running supplicant can re-read its configuration; a later change restarts it on the saved file's own path.
4. Any failure before publishing (no association in 30 s, the supplicant does not start, no lease, the store cannot
   be written) removes the candidate, leaves the saved file byte for byte as it was, and restarts the supplicant on
   it.

Connect, join, forget, reconnect and down share one operation lock (bounded wait of 60 s, then "Wi-Fi is busy with
another operation"); the supplicant does not inherit it. Forgetting the network in use restarts the supplicant on the
remaining networks, or stops it with the address released and the rejoin-at-boot flag cleared.

## The store

- Global lines and every other network block are copied **byte for byte** (802.1X, hidden-network settings,
  comments).
- The block being connected keeps its other settings and gets only a new key and priority. A block that is not a
  plain pass-phrase or open network is refused ("forget it first").
- If any part of the file is not understood (text outside blocks, an unclosed block, a name in a form the tool does
  not decode, another kind of block, more than 64 networks, more than 256 KiB) or the file cannot be read, **every**
  change is refused and the file is untouched. Only a missing or empty file is an empty list. Refusing is recoverable;
  a wrong rewrite is not.
- A full list (64) refuses a new network rather than dropping one; updating and forgetting still work.
- A new network's name is written as hex and its pass-phrase as the derived key (PBKDF2-HMAC-SHA1, 4096 rounds, as
  `wpa_passphrase`; checked against the IEEE test vector). Accepted: name 1 to 32 bytes; password 8 to 63 printable
  ASCII characters, 64 hex digits, or blank (open).
- Every read-modify-write holds a bounded lock (10 s).

| Tool exit | State of the store | What `flip-wifi` does |
|---|---|---|
| 0 | replaced and synced | continues |
| 1 or 2 | **unchanged** (failure or refusal before the rename) | connect: back to the previous list, "network could not be saved"; forget: "network not forgotten" |
| 3 | **replaced**, but the directory sync after the rename failed: in effect now, may not survive a power cut | keeps the connection, logs "saved, but not confirmed on disk"; no automatic retry |

Before each replacement the old store is hard-linked as `<store>.previous` (0600), so the earlier list can be
recovered by hand. Forget removes the key from the store, `.previous` and the supplicant's path.

## Secrets

The password goes from the caller's stdin to the config tool's stdin and nowhere else: not into an argument or the
environment of any process started (`wpa_supplicant`, `wpa_cli`, `dhcpcd`, `pkill`, `ip`, busybox, the re-executed
locked command), not into output, logs or error text. `<store>.previous` holds keys exactly as the store does, with
the same mode.

## The address: one owner

Every address request goes through `flip-wifi-event`. A connection attempt calls it directly and waits (`ACQUIRE`,
before saving); every later association is handled by a watcher, `wpa_cli -B -i wlan0 -a flip-wifi-event`, which
sleeps on the supplicant's control socket. Events: `CONNECTED` (an association on a different network, or on the same
one without an address, releases the old address and requests a new one; moving between access points of the same
network asks nothing), `ACQUIRE`, `DISCONNECTED` (the address is kept for a quick rejoin; the next association on
another network releases it first) and `RELEASE`. Events are serialised.

- **With every supplicant.** `flip-wifi` starts a supplicant in exactly one function. Before it does (and in `down`),
  the previous watcher is stopped, a new *generation* begins, and a request in flight is cancelled and confirmed gone
  (5 s bound). The watcher is then started for connect/join (after saving), the restore after a failed attempt,
  `reconnect` (before waiting for an association, so a boot out of range is covered) and `forget` when networks
  remain. Because the supplicant can associate before the watcher listens, the handler also runs once right after
  the watcher starts.
- **Nothing stale acts.** The watcher and every request carry their generation; the handler refuses to start, or to
  record a result, once it has changed, and checks the live network identity before recording.
- **Only what it started is stopped.** The watcher and an in-flight request are recorded as pid plus start time; a
  process is signalled only if both match and it has the expected name.
- **A watcher that cannot start** is logged ("address watcher not started: a network joined later will get no address
  until Wi-Fi is restarted") and shown by `flip-wifi status`; the exit codes stay 0 / 1 / 3.
- **When the old owner cannot be stopped, nothing changes.** If the new generation cannot be recorded, the watcher or
  a request survives KILL, the event lock is not obtained in its bound, or a lease client or the address is left:

| Command | Result |
|---|---|
| connect / join / reconnect | exit 1, "Wi-Fi left as it was: its previous address handling could not be stopped"; supplicant not restarted, candidate discarded, saved file byte-identical, watcher started again for the network still up |
| forget (Wi-Fi running) | checked before the list is touched: exit 1, "network not forgotten. ...", saved file byte-identical |
| down | Wi-Fi is switched off regardless; exit 1, "wlan off, but an address client is still running" |

### The lease client: dhcpcd

The image has Debian's `dhcpcd-base` (10.1.0) and no `isc-dhcp-client` (tools/install/manifest.txt retires it;
configure-rootfs.sh purges it from an older tree). dhcpcd separates privileges: the processes that read the network run
as the `dhcpcd` user in a chroot; a privileged proxy applies addresses and routes.

- **Request:** `dhcpcd -f /usr/share/flip/dhcpcd.conf -4 -w -t 40 -m 0 wlan0`. With an address it forks to the
  background and stays as the renewer (exit 0); it gives up after 40 s, with `timeout 45` as the bound if it hangs.
  Metric 0 keeps Wi-Fi's default route in front of mobile data's (600, data_connection.py).
- **Release:** `dhcpcd -4 -k wlan0` (the server is told, the address and routes go, the renewer exits); then `-x` for
  one that is left; then TERM and KILL, the address flushed, and a check that none is left. A request that fails or
  runs out of time is followed by the same stop.
- **Owned processes:** every `dhcpcd` process of the interface and its descendants. dhcpcd rewrites its children's
  titles (`dhcpcd: [network proxy] wlan0 [ip4]`, or with the address instead of the interface), so they are found by
  name and descent, not by a pid file.
- **What it sends** (/usr/share/flip/dhcpcd.conf), as stock's IpClient: IPv4 only, the client identifier from the
  hardware address, **no host name and no vendor class**; servers, domain, routes and MTU taken; no 169.254 address
  when no server answers; the hostname and timesyncd hooks off (the phone keeps its name and takes its time from the
  network). Its resolv.conf hook writes /etc/resolv.conf (data_connection.py writes it only when no other default route
  exists).

### Clock

After an address is obtained, network time is asked once by SNTP through the time tool: `flip-nitz --apply --sntp
ADDRESS ...` with up to four addresses of `pool.ntp.org` (stock's default server on this build). The tool owns the
rules (tools/telephony/nitz/README.md): only with Automatic date & time on, only when telephony has given no time in
the last 24 hours, the system clock when it is off by more than stock's 2 s, then the hardware clock, written and read
back. A failure is logged to the kernel log, never fatal. The job runs in the background with its input and output
detached, so it neither holds a caller's pipe nor can read the password.

## The GUI

The Wi-Fi list reads the six-column `scan` output, validates bounded fields and keeps the hex identity apart from the
display text (no escape decoding: a literal `back\x41` stays literal). The row shows strength plus Connected or Saved.
Connected opens Details; a saved network runs `join --hex`; an open network runs `connect --hex` with an empty stdin
line; a new secured network opens the password editor. Options offers Forget for a saved network (and Details of the
connected one offers it on the centre key), behind the shared confirmation; the command completes if the user leaves
the page, and the list re-reads the saved list and rescans after every result. Exit 3 is reported as uncertain
durability. Scans are cancellable page-owned reads; association is protected across Home and calls. Opening Wi-Fi
powers an absent interface; a rescan does not.

Captures (synthetic names, mocked commands): list,
password,
details,
dark.

| Saved network Options | Confirmation | Updated list |
| --- | --- | --- |
| !Saved network Options | !Forget network confirmation | !Updated Wi-Fi list |

## Tests

- `tests/test_wifi_backend.py`: private directories, stub commands recording arguments, environment and open files.
  New network saved only after it worked; update in place; hostile and non-ASCII names; rejected input; failed
  association (never, or onto an old network); supplicant that will not start; storage failing at saving; open
  network; raw key; the two-argument form; forget, including the network in use; the clock tool's arguments; busy
  store; saved content kept byte for byte; eleven kinds of file or change that must be refused; faults before and
  after the rename; the lock not left held or inherited; a forgotten key absent from every file; `scan` read-only
  (no power-on), with a busy driver and with no scan.
- `tests/test_wifi_event.py`: the handler's events, bounds and serialisation.
- `tests/test_wifi_lifecycle.py`: the watcher as a real background process and a stand-in lease client that forks,
  detaches and stays resident as dhcpcd does. One request per connection; lease before saving; watcher only after
  saving; old watcher gone before the next supplicant; boot out of range, later association, another access point of
  the same network, a move to another saved network with a reused id; `down` stops everything and late events do
  nothing; a request in flight cancelled within its bound; only the recorded process stopped (bystander, reused pid,
  junk); exactly one renewer through join, a second join, reconnect and forget, none after down; injected survivors
  (`FLIP_WIFI_TEST_FAULT=client-survives`, `process-survives`) leave the saved file, supplicant, renewer, address and
  marker as they were.
- Single-rule mutations of the scripts and the handler fail these tests.

## Verified on the phone

On one saved 2.4 GHz network: scan (rows, saved and connected marks; association and the power state untouched),
`join --hex` and Connect with the stored key on stdin (association plus lease in about 5 s; no key in any process
command line; store 0600 with every network kept; candidate and saved file one inode), a wrong key (fails after about
34 s, saved bytes identical, candidate removed, the previous association back), a disconnect and reconnect recovered by
the watcher (1.5 s: one renewer, a default route, DNS), `down` (nothing left running) and `reconnect`, the lease from
dhcpcd (metric-0 default route, resolv.conf, only the proxy as root, no orphans when the proxy is killed), and the GUI
journey `wifi_mark`. Forget ran on the phone only against mocked commands.

Not yet proven on the phone: a second real network and moving between two, a non-ASCII access point, forgetting a
real network, boot out of range then walking into range, suspend and resume while associated, a DHCP server that does
not answer, a real renewal (T1), a power cut during a save.

## Limits

- A saved enterprise (802.1X) network is kept but cannot be re-keyed from the phone, and none can be created.
- A store the tool does not fully understand blocks adding and forgetting until it is repaired by hand.
- The two-argument form exposes the password on the caller's own command line.
- The GUI has no list of saved networks out of range.
- IPv6 is whatever the kernel does by itself.
- Between listing a process and signalling it, a pid could in principle be recycled (no pidfd in shell); a watcher
  that survives KILL is left behind when a refusal starts a new one (its events are refused by generation).
