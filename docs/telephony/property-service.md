# Bounded Android property service under Debian

The preload reader (libpropshim) streams the complete property file with bounded 4.5 KiB buffers,
preserving last-value semantics across read boundaries and interrupted reads.
Empty values, long lines and a final line without a newline are handled.

The property service (android-shim) publishes an atomic, deduplicated snapshot on
each set. Repeated updates occupy space for one value per key. Readers see a
complete old or new file. Invalid framed input and failed writes return the
stock property error codes rather than reporting success. Logs contain keys and
result codes, rather than property values.

Five host regressions cover reads after 64 KiB, chunk boundaries, empty/missing
properties, value limits, duplicate compaction, malformed payloads and write
failure. The bionic reader and static ARM service both build cleanly.

On the phone: 40 updates through the real property socket turned a 10,526-byte append log into a 1,917-byte snapshot,
every key unique and the last value right, with LTE and IMS registered throughout. A 24-hour soak of the property
service has not been run.
