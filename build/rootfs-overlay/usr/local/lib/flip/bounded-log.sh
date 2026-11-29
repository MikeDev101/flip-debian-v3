# Bounded diagnostics for the shell services (REQ-R4). Sourced, POSIX sh.
#
# Two kinds of writer, two rules; nothing appends to a file without one of them:
#   bounded_log FILE [LIMIT]   a writer that runs and ends (a boot step, an airplane-mode change, a chip start):
#                              before it appends, a FILE of LIMIT bytes or more (default 128 KiB) becomes FILE.1
#                              (the older FILE.1 goes). The pair stays under 2 x LIMIT plus one run's output. Both
#                              are private (0600). A power cut can only land before or after the rename(2).
#   logged COMMAND [ARG...] &  a writer that stays (a daemon, a supervisor): its stdout and stderr go to the
#                              native collector (android-shim --log-exec: /var/log/android-shim.log, 2 x 2 MiB,
#                              0600, rotated by its owner). Always started in the background: the function execs,
#                              so $! is the daemon's own pid. Without android-shim (a host test) its output is dropped.
bounded_log() {
	if [ -f "$1" ] && [ "$(wc -c < "$1")" -ge "${2:-131072}" ]; then mv -f "$1" "$1.1" || return 1; fi
	(umask 077; : >> "$1") && chmod 0600 "$1"
}

logged() {
	shim=${FLIP_LOG_SHIM:-/usr/local/sbin/android-shim}
	[ ! -x "$shim" ] || exec "$shim" --log-exec "$@"
	exec "$@" > /dev/null 2>&1          # never the caller's descriptors: a job's pipe would never reach its end
}
