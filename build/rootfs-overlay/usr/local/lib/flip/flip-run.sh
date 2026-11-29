# Root's fixed names in /run (docs/platform/privileges.md "Root's names in /run"). Sourced, POSIX sh; the
# boot ramdisk carries the same file (build/mkboot.sh). /run is a sticky folder other users may create names in, so a
# name a root script uses there may already be someone else's link, FIFO or file. The C (build/tools/flip-run-file.h)
# and Python (flip_run.py) helpers keep the same rules.
#   run_marker PATH        a marker root made: a regular file of root's (stat without following: a link, or another
#                          user's file, counts as absent). Readers decide with this, never with [ -e ].
#   run_write PATH MODE    PATH replaced by standard input as root's file of MODE: a private temporary file renamed
#                          over it, so whatever was there (a link, a FIFO, another user's file) is never written
#                          through; such an entry is replaced and a line "flip-run: PATH: replaced: ..." goes to the
#                          kernel log. A directory there is refused (status 1, logged).
#   run_mark PATH          root's marker at PATH: its time refreshed, or made empty (as run_write).
#   run_dir PATH MODE [OWNER[:GROUP]]   PATH a directory root made (created with MODE when absent), then given MODE
#                          and OWNER. A link or anything else is refused (status 1, logged); one OWNER had before
#                          (the GUI's own folder) is taken back to root first, so nobody can swap it while its mode is
#                          set.
# Root is the caller's own user (every caller runs as root); FLIP_RUN_OWNER names another for host tests, and
# FLIP_RUN_STAT another stat (the ramdisk's busybox after switch_root).
run_owner_() { printf '%s' "${FLIP_RUN_OWNER:-$(id -u)}"; }
run_kind_() { ${FLIP_RUN_STAT:-stat} -c '%u|%F' -- "$1" 2>/dev/null; }
run_note() {
	echo "flip-run: $1: $2" > /dev/kmsg 2>/dev/null || echo "flip-run: $1: $2" >&2
}
run_marker() {
	case "$(run_kind_ "$1")" in "$(run_owner_)|regular file" | "$(run_owner_)|regular empty file") return 0 ;; esac
	return 1
}
run_write() {
	if [ -d "$1" ] && [ ! -L "$1" ]; then run_note "$1" "refused: a directory"; return 1; fi
	if [ -e "$1" ] || [ -L "$1" ]; then run_marker "$1" || run_note "$1" "replaced: not a regular file of root's"; fi
	run_tmp_=$(mktemp "$(dirname -- "$1")/.$(basename -- "$1").XXXXXX") || return 1
	if cat > "$run_tmp_" && chmod "$2" "$run_tmp_" && mv -f -T "$run_tmp_" "$1"; then return 0; fi
	rm -f "$run_tmp_"; return 1
}
run_mark() {
	if run_marker "$1"; then touch -c -- "$1"; else run_write "$1" 0644 < /dev/null; fi
}
run_dir() {
	[ ! -L "$1" ] || { run_note "$1" "refused: a link"; return 1; }
	[ -e "$1" ] || mkdir -m "$2" -- "$1" 2>/dev/null || [ -d "$1" ] || { run_note "$1" "refused: cannot be made"; return 1; }
	run_had_=$(run_kind_ "$1") run_for_=
	[ -z "${3-}" ] || run_for_=$(id -u -- "${3%%:*}" 2>/dev/null) || { run_note "$1" "refused: no user ${3%%:*}"; return 1; }
	case "$run_had_" in
	"$(run_owner_)|directory") ;;
	"$run_for_|directory") chown -h "$(run_owner_)" -- "$1" && [ "$(run_kind_ "$1")" = "$(run_owner_)|directory" ] \
		|| { run_note "$1" "refused: not taken back"; return 1; } ;;
	*) run_note "$1" "refused: not a directory of root's (${run_had_:-gone})"; return 1 ;;
	esac
	chmod "$2" -- "$1" && { [ -z "${3-}" ] || chown -h -- "$3" "$1"; }
}
