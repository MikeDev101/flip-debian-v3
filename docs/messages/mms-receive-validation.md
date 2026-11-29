# Incoming MMS: retrieval

Incoming MMS retrieval applies the phone's stock carrier rules ([mms-stock-audit.md](mms-stock-audit.md)): the
transaction-ID suffix, the report destination, stock's HTTP identity headers on GET and POST (case-insensitive
overrides, no duplicate MDN header; the TCL 4058G user-agent profile), and connection close. Other carriers keep their
own stock rules and defaults.

## Acceptance on the phone

One retrieval of a real incoming picture message on the test SIM:

| Check | Result |
| --- | --- |
| Parent message | Received |
| MMS transaction | acknowledged |
| Stored SMIL | 241 bytes, size and hash match |
| Stored PNG | 9382 bytes, size and hash match |
| Database | quick_check OK |
| Cellular MMS bearer | released after completion |
| URL rule | transaction ID appended to a trailing `=` |

The image was inspected privately; it holds subscriber data, so its contents, notification URL and HTTP identity stay
out of Git and screenshots. Picture messages are now received routinely on the phone (journeys `mms_heads_up`,
`picture_bubble`, `mms_power_cut`). This is one carrier: other SIMs are covered by data only.

The installed MMS modules and data files match the source, and a read-only call of the configuration builder (with no
subscriber number read) confirms the stock profile URL and the connection-close rule.

## Tests

28 MMS codec, network and store tests, 5 stock HTTP identity tests, 4 carrier-rule tests and 2 receive-path HTTP
tests. The store tests cover a carrier with the transaction-ID and report-location rules and one without, content
made durable before the report is sent, content kept when only the report fails, and no automatic retry of an
ambiguous send.

## Not covered

Delivery and read reports for our own sends (none are requested), and physical tests with other carriers' SIMs.
