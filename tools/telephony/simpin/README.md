# SIM PIN / PUK in the radio adapter

`build/tools/rild-simpin.h` (in `flip-rild.c`); request table from [R](../../../docs/telephony/R-sim-pin-abi.md).
The payload element counts are the AOSP ones.

| Command | Request | Reply |
|---|---|---|
| `AT+FLIPPIN=<4-8 digits>` | 2 | `OK`, or `+FLIPPIN: <attempts left>` then `ERROR sim code 3` |
| `AT+FLIPPUK=<8 digits>,<new PIN>` | 3 | same |
| `AT+FLIPPINCHANGE=<old>,<new>` | 6 | same |
| `AT+FLIPPINLOCK=<0|1>,<PIN>` | 43 | same |
| `AT+FLIPPINLOCK?` | 42 | `+FLIPPINLOCK: 0|1` |

Safety: anything that cannot be a PIN or PUK is refused before it reaches the SIM (a typing slip never costs an
attempt); codes are held only on the stack for the one request, wiped after, and never written to the event
stream (tested). The integer result is read through its own request kind: the generic path would read it as a
string array. Tests: `patches/test_rild_simpin.py` (simulated SIM, sanitizer-clean).

**On the phone: only with a SIM whose PIN is known. Never test PUK entry on a live SIM.**
