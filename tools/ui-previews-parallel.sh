#!/bin/bash
# The complete set of captures of tools/ui-previews-all.sh, in N shards at once (default 4). The tree is frozen once
# (a private copy with the GUI built), then N private environments each run the whole driver, every fixture step in
# its order, and render only their own captures (tools/ui-preview-owner.sh). docs/ui is written only after every
# shard has ended and the set checks out.
#   tools/ui-previews-parallel.sh [N]
# Ends as the serial run does: exit 0 for the complete set; "CAPTURES FAILED" (the named captures keep their old
# pictures, the rest are merged) or "CAPTURES INCOMPLETE" (nothing merged) and a non-zero exit otherwise.
# FLIP_UI_PREVIEW_KEEP=DIR keeps the shards' logs, capture lists and state audits in DIR.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
n=${1:-4}
refuse() { echo "ui-previews-parallel: $*" >&2; exit 2; }
[[ $n =~ ^[1-9][0-9]?$ ]] || refuse "usage: tools/ui-previews-parallel.sh [SHARDS, 1 to 99]"
[ "$(id -u)" != 0 ] || refuse "not as root: the previews' default paths (/run, /etc/flip, /var/lib/flip) must stay out of every shard's reach"
[ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || refuse "a complete run takes no FLIP_UI_PREVIEW_SCREENS; tools/ui-previews-all.sh renders a chosen few"
for v in FLIP_UI_PREVIEW_SHARD FLIP_UI_PREVIEW_OUT FLIP_UI_PREVIEW_SEEN FLIP_UI_PREVIEW_RECEIPT FLIP_UI_PREVIEW_STATE \
         FLIP_UI_PREVIEW_STATE_LOG FLIP_UI_PREVIEW_GROUP FLIP_UI_PREVIEW_EVERY_SHARD FLIP_UI_PREVIEW_BUDGET_LOG FLIP_UI_FROZEN; do
    [ -z "${!v:-}" ] || refuse "$v is this runner's to set, not its caller's"
done
run=$(mktemp -d "${TMPDIR:-/tmp}/uipp.XXXXXX")
socket="$run/$((n - 1))/tmp/tmp.XXXXXXXXXX/radio"          # the longest path a shard's preview radio listens on
[ ${#socket} -le 107 ] || { rm -rf "$run"; refuse "TMPDIR is too deep for a Unix socket ($socket); use a shorter one"; }
declare -A shard_of=()                                     # the shards still running: process group -> shard

stop() {   # every running shard's process group (its driver, qemu, servers, producers): TERM, then KILL after 5 s
    local pid tries alive
    for pid in "${!shard_of[@]}"; do kill -TERM -- "-$pid" 2>/dev/null || true; done
    for tries in $(seq 50); do
        alive=; for pid in "${!shard_of[@]}"; do ! kill -0 -- "-$pid" 2>/dev/null || alive=1; done
        [ -n "$alive" ] || break; sleep 0.1
    done
    for pid in "${!shard_of[@]}"; do kill -KILL -- "-$pid" 2>/dev/null || true; done
    wait 2>/dev/null || true
    shard_of=()
}
keep() {
    [ -n "${FLIP_UI_PREVIEW_KEEP:-}" ] || return 0
    local k; mkdir -p "$FLIP_UI_PREVIEW_KEEP"
    for k in $(seq 0 $((n - 1))); do
        [ ! -d "$run/$k" ] || for f in .seen .seen.budgets.jsonl .end .state .exit; do [ ! -e "$run/$k/$f" ] || cp "$run/$k/$f" "$FLIP_UI_PREVIEW_KEEP/$k$f"; done
        [ ! -e "$run/$k.log" ] || cp "$run/$k.log" "$FLIP_UI_PREVIEW_KEEP/$k.log"
    done
}
trap 'status=$?; stop; keep; rm -rf "$run"; exit $status' EXIT
trap 'echo "ui-previews-parallel: cancelled; every shard stopped, nothing merged" >&2; exit 130' INT TERM HUP
incomplete() { echo "CAPTURES INCOMPLETE: $*; every shard stopped, nothing merged into docs/ui" >&2; exit 1; }

# One build, frozen: a copy of the working tree (tracked and new files, as they are now) with the built GUI. No shard
# runs make (FLIP_UI_FROZEN), and edits to the repository during the run do not reach the shards.
started=$(date +%s)
make -s -C "$R/build/gui" -j8
make -s -C "$R/build/flipterm"
tree=$run/tree
(cd "$R" && git ls-files -coz --exclude-standard | while IFS= read -r -d '' f; do [ ! -e "$f" ] || printf '%s\0' "$f"; done |
    tar --null --no-recursion -T - -cf -) | tar -C "$run" --one-top-level=tree -xf -
for built in build/gui/flip-ui build/gui/obj build/gui/lvgl build/flipterm/flipterm build/flipterm/obj \
             build/rootfs-overlay/usr/share/flip/wallpapers; do      # made by builds, not tracked; read by the captures
    [ ! -e "$R/$built" ] || { mkdir -p "$(dirname "$tree/$built")"; cp -aT "$R/$built" "$tree/$built"; }
done
# The local LVGL cache can contain its historical recursive convenience link.
# Drop only that known link in the private copy; never let it escape the freeze
# into mutable main sources, and refuse any other link back into the source tree.
lvgl_loop="$tree/build/gui/lvgl/lvgl"
if [ -L "$lvgl_loop" ] && [ "$(readlink -m -- "$lvgl_loop")" = "$R/build/gui/lvgl" ]; then
    rm -- "$lvgl_loop"
fi
while IFS= read -r -d '' link; do
    target=$(readlink -m -- "$link")
    case "$target" in "$R"|"$R"/*) incomplete "frozen input link points back into the source tree: ${link#"$tree/"}";; esac
done < <(find "$tree" -type l -print0)

make -s -q -C "$tree/build/gui" flip-ui && make -s -q -C "$tree/build/flipterm" ||
    incomplete "the tree changed while it was being frozen; run again"

touch "$run/launched"
for k in $(seq 0 $((n - 1))); do
    mkdir -p "$run/$k/tmp"
    FLIP_UI_PREVIEW_SHARD=$k/$n FLIP_UI_PREVIEW_OUT=$run/$k FLIP_UI_PREVIEW_SEEN=$run/$k/.seen \
    FLIP_UI_PREVIEW_RECEIPT=$run/$k/.end FLIP_UI_PREVIEW_STATE=$run/$k/tmp FLIP_UI_PREVIEW_STATE_LOG=$run/$k/.state \
    FLIP_UI_FROZEN=1 TMPDIR=$run/$k/tmp setsid "$tree/tools/ui-previews-all.sh" > "$run/$k.log" 2>&1 < /dev/null &
    shard_of[$!]=$k
done
echo "ui-previews-parallel: $n shards running ($run)"
declare -A took=()
while [ ${#shard_of[@]} -gt 0 ]; do
    ended=; set +e; wait -n -p ended "${!shard_of[@]}"; status=$?; set -e
    [ -n "$ended" ] || continue
    k=${shard_of[$ended]}; took[$k]=$(( $(date +%s) - started ))
    printf 'pid=%s pgid=%s exit=%s elapsed=%s\n' "$ended" "$ended" "$status" "${took[$k]}" > "$run/$k/.exit"
    # The end marker precedes Bash's EXIT cleanup. It proves that the body reached its end, not that the
    # driver exited successfully: e.g. SIGTERM during cleanup must never become a green complete run.
    live=$(ps -eo pid=,pgid=,stat= | awk -v group="$ended" '$2 == group && $3 !~ /^Z/ { print $1 }') ||
        incomplete "cannot inspect shard $k cleanup"
    if [ -n "$live" ]; then
        kill -KILL -- "-$ended" 2>/dev/null || true
        incomplete "shard $k left live processes behind (stopped)"
    fi
    if [ ! -s "$run/$k/.end" ]; then
        tail -n 15 "$run/$k.log" | sed "s/^/  shard $k: /" >&2
        incomplete "shard $k stopped before its end (exit $status)"
    fi
    if [ "$status" -eq 0 ] && [ "$(cat "$run/$k/.end")" = complete ]; then
        :
    elif [ "$status" -eq 1 ] && ! grep -qv '^failed ' "$run/$k/.end"; then
        : # Named capture failures are a completed body with the driver's documented exit1.
    else
        incomplete "shard $k ended with unexpected status $status or invalid end receipt"
    fi
    echo "ui-previews-parallel: shard $k ended after ${took[$k]} s (exit $status, no live descendants): $(head -c 200 "$run/$k/.end" | tr '\n' ' ')"
    unset "shard_of[$ended]"
done

# The set: every shard reached the same captures in the same order (the driver's control flow and fixtures ran
# alike); each capture was rendered by its owner alone; nothing else was rendered.
for k in $(seq 1 $((n - 1))); do
    cmp -s "$run/0/.seen" "$run/$k/.seen" || incomplete "shard $k reached other captures than shard 0 (diff $run/0/.seen $run/$k/.seen)"
done
[ -s "$run/0/.seen" ] || incomplete "no capture was reached"
declare -A owner=() failed=()
for k in $(seq 0 $((n - 1))); do
    while read -r word line; do [ "$word" != failed ] || failed[${line%%:*}]=1; done < "$run/$k/.end"
done
problems=()
while IFS=$'\t' read -r file group; do
    o=$(FLIP_UI_PREVIEW_GROUP=$group "$tree/tools/ui-preview-owner.sh" --of "$n" "$file")
    [ -z "${owner[$file]:-}" ] || [ "${owner[$file]}" = "$o" ] || problems+=("$file is owned by shards ${owner[$file]} and $o")
    owner[$file]=$o
done < "$run/0/.seen"
for file in "${!owner[@]}"; do
    [ -f "$run/${owner[$file]}/$file" ] || [ -n "${failed[${file%.png}]:-}" ] || problems+=("$file: not rendered")
done
for k in $(seq 0 $((n - 1))); do
    for f in "$run/$k"/*; do
        [ -f "$f" ] || continue; file=${f##*/}
        [ "${owner[$file]:-}" = "$k" ] || problems+=("$file: rendered by shard $k, which does not own it")
    done
done
# A picture written into the frozen tree's docs/ (a helper that ignores FLIP_UI_PREVIEW_OUT) would be lost unseen.
while IFS= read -r f; do problems+=("${f#"$tree"/} was written into docs/ directly: give that helper FLIP_UI_PREVIEW_OUT and tools/ui-preview-owner.sh")
done < <(find "$tree/docs" -newer "$run/launched" -type f 2>/dev/null)
# A capture that changed fixture state, rendered in one shard only, would leave the others with another state.
while IFS=$'\t' read -r name marked paths; do
    [ "$marked" = every-shard ] || problems+=("$name changed fixture state ($paths) but runs in one shard only: mark it FLIP_UI_PREVIEW_EVERY_SHARD=1, or FLIP_UI_PREVIEW_SCRATCH=PATH if the driver remakes PATH before any other capture reads it")
done < <(cat "$run"/[0-9]*/.state 2>/dev/null || true)
[ ${#problems[@]} = 0 ] || { printf '  %s\n' "${problems[@]}" | head -n 40 >&2; incomplete "${#problems[@]} problems with the set"; }

# The merge: only now does docs/ui change.
for k in $(seq 0 $((n - 1))); do
    for f in "$run/$k"/*; do [ ! -f "$f" ] || cp "$f" "$R/docs/ui/"; done
done
cp "$R/docs/ui/02-apps.png" "$R/docs/preview-flip-menu-qemu.png"      # as tools/ui-previews-all.sh does serially
shards=$(for k in $(seq 0 $((n - 1))); do printf '%s ' "${took[$k]}s"; done)
if [ ${#failed[@]} -gt 0 ]; then
    echo "CAPTURES FAILED (their old pictures are kept):" >&2
    for k in $(seq 0 $((n - 1))); do sed -n "s/^failed /  /p" "$run/$k/.end"; done >&2
    exit 1
fi
echo "ui-previews-parallel: CAPTURES COMPLETE: ${#owner[@]} files from $n shards in $(( $(date +%s) - started )) s (shards: $shards)"
