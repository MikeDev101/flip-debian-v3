# One-shot modem client with private input

`flip-modemd -c-` reads one command from stdin (with an optional final newline or CRLF), so a PIN, PUK or service reply
never appears in argv or a shell. It accepts at most 4095 command bytes and refuses empty input, embedded NUL, control
characters, several records and overflow before opening the socket. The client never prints the command; responses
are forwarded unchanged. `FLIP_MODEM_SOCK` selects a test endpoint; the normal one is `/run/flip-modem.sock`. The stock
RIL remains the only modem owner and no daemon is added.

The GUI uses `job_run_argv_input` with argv `{"flip-modemd","-c-",NULL}` and the complete command on stdin
([gui-job-input](../platform/gui-job-input.md)). Typed interfaces of the bridge still own the validation and privacy of
their answers.

Both this mode and the older `-c COMMAND` mode handle short writes and EINTR on both descriptors, carry line state
across reads, and succeed only when the last complete non-empty line is exactly `OK`; a truncated final line, EOF
without a final line, a final error, a read or write failure or a timeout is a failure. The receive allowance (250 s)
is one absolute monotonic deadline, with a 1 MiB response bound; the client blocks in poll until data or the deadline.

Tests: fragmented CRLF and final status, a final error after intermediate success, truncated, NUL and long lines,
private stdin, local validation, the argv mode, forced short writes and EINTR, an unresponsive backend; deliberate
regressions fail them. Checked on the phone, read-only: `CIREG` and `DATALIST` answered, malformed stdin refused
without echo, the backend unchanged.
