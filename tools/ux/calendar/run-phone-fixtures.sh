#!/bin/sh
# Only inside tools/flip run's disposable /var/tmp directory, never the real Calendar.
set -eu
# --root-lock: one empty fixture lock beside data, root's 0644 as /run/lock/flip-modem.lock is, made here before the
# uid transition: the fixture's user may take it read-only, never write or replace it. Never a real lock path.
# stat runs under LC_ALL=C so its %F type description is the same English words on every handset locale.
# On a refusal or a failing program, set -e exits before the final check: the lock is left inside this disposable
# directory, which tools/flip run's EXIT trap removes; nothing here claims it unchanged or removed in that case.
# --root-phase: the program runs twice, first as root (with --root-phase before its arguments, a minimal environment
# and its own rootdata, root's 0700 beside data) for what only root can set up (a spool of the radio's, another uid's
# files, a process of another uid), then as flip-ui exactly as without the flag. Root's run reads code only from this
# root-owned directory; rootdata must be empty after it and is removed. Exclusive with --root-lock. Never a real path.
lock=
if [ "${1:-}" = --root-lock ]; then
    lock=fixture-modem.lock; shift
    [ "${1:-}" = --program ] || { echo '--root-lock requires --program' >&2; exit 2; }
fi
root_phase=
if [ -z "$lock" ] && [ "${1:-}" = --root-phase ]; then
    root_phase=rootdata; shift
    [ "${1:-}" = --program ] || { echo '--root-phase requires --program' >&2; exit 2; }
fi
if [ "${1:-}" = --program ] && [ "$#" -ge 2 ]; then
    case "$2" in ''|*[!A-Za-z0-9_-]*) echo 'invalid fixture program name' >&2; exit 2;; esac
else
    case "$#:${1:-}" in
        0:|1:--performance) ;;
        *) echo 'usage: run-phone-fixtures.sh [--performance | --program NAME [ARG...]]' >&2; exit 2;;
    esac
fi
case "$PWD" in /var/tmp/flip-run.*) ;; *) echo 'not a private flip-run directory' >&2; exit 2;; esac
if [ -n "$root_phase" ]; then
    # Root runs code from this stage only after measuring it, before anything here changes it: the stage itself
    # (tools/flip run's mktemp directory, reached without a link) must be root's 0700, and each staged entry one
    # regular file with a single link (tar keeps the host's owner and modes: uid 1000 is aid_system on the handset).
    # Then every entry becomes root's, without group or other write, and is measured again. Every inspection is assigned
    # and checked first: a stat or find that fails refuses, whatever it printed (an empty answer is not "none found").
    [ "$(pwd -P)" = "$PWD" ] || { echo 'fixture stage is reached through a link' >&2; exit 1; }
    measured=$(LC_ALL=C stat -c '%u:%g %a %F' -- .) || { echo 'fixture stage could not be inspected' >&2; exit 1; }
    printf 'fixture stage=%s\n' "$measured"
    [ "$measured" = '0:0 700 directory' ] || { echo 'fixture stage is not root 0700' >&2; exit 1; }
    found=$(find . -mindepth 1 \( ! -type f -o -links +1 \) -print) ||
        { echo 'fixture stage could not be inspected' >&2; exit 1; }
    [ -z "$found" ] || { echo 'fixture stage holds a link, a directory or a special file' >&2; exit 1; }
    find . -mindepth 1 -maxdepth 1 -type f -exec chown 0:0 {} + -exec chmod go-w {} + ||
        { echo 'fixture stage entries could not be made root-owned' >&2; exit 1; }
    found=$(find . -mindepth 1 \( ! -type f -o -links +1 -o ! -user 0 -o ! -group 0 -o -perm /022 \) -print) ||
        { echo 'fixture stage could not be inspected' >&2; exit 1; }
    [ -z "$found" ] || { echo 'fixture stage entries are not root-owned and unwritable by others' >&2; exit 1; }
    echo 'fixture stage entries root-owned, single regular files, no group or other write'
fi
chgrp flip-ui .
# Python FileFinder must list the staged module directory; only the fixture group may read it.
# Its writable data remains private to flip-ui (0700), and no world access is granted.
chmod 0750 .
mkdir data
chown flip-ui:flip-ui data
chmod 0700 data
if [ -n "$lock" ]; then
    if [ -e "$lock" ] || [ -L "$lock" ]; then echo 'fixture lock already exists' >&2; exit 1; fi
    (umask 022; set -C; : > "$lock")
    chown 0:0 "$lock"
    chmod 0644 "$lock"
    measured=$(LC_ALL=C stat -c '%u:%g %a %F' -- "$lock")
    printf 'fixture lock=%s\n' "$measured"
    [ "$measured" = '0:0 644 regular empty file' ] || { echo 'fixture lock is not root 0644' >&2; exit 1; }
fi
if [ -n "$root_phase" ]; then
    if [ -e "$root_phase" ] || [ -L "$root_phase" ]; then echo 'root fixture data already exists' >&2; exit 1; fi
    (umask 077; mkdir -- "$root_phase")
    chown 0:0 "$root_phase"
    chmod 0700 "$root_phase"
    measured=$(LC_ALL=C stat -c '%u:%g %a %F' -- "$root_phase")
    printf 'fixture root data=%s\n' "$measured"
    [ "$measured" = '0:0 700 directory' ] || { echo 'root fixture data is not root 0700' >&2; exit 1; }
    filesystem=$(findmnt -n -o FSTYPE -T "$PWD/$root_phase")
    printf 'fixture root filesystem=%s\n' "$filesystem"
    [ "$filesystem" = ext4 ] || { echo 'persistent ext4 root fixture filesystem required' >&2; exit 1; }
fi
filesystem=$(findmnt -n -o FSTYPE -T "$PWD/data")
printf 'fixture filesystem=%s\n' "$filesystem"
[ "$filesystem" = ext4 ] || { echo 'persistent ext4 fixture filesystem required' >&2; exit 1; }
printf 'fixture uid='
runuser -u flip-ui -- id -u
if [ "${1:-}" = --program ]; then
    program=$2; shift 2
    if [ -n "$root_phase" ]; then
        printf 'fixture root phase uid='
        id -u
        env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin CAL_TEST_TMPDIR="$PWD/$root_phase" "./$program" --root-phase "$@"
    fi
    runuser -u flip-ui -- env CAL_TEST_TMPDIR="$PWD/data" "./$program" "$@"
elif [ "${1:-}" = --performance ]; then
    runuser -u flip-ui -- ./calendar-benchmark prepare "$PWD/data"
    runuser -u flip-ui -- ./calendar-benchmark measure "$PWD/data"
    # Only this disposable fixture's generated files; no user store is opened.
    find data -mindepth 1 -maxdepth 1 -type f -delete
else
    for test in test_cal_rules test_cal_faults; do
        runuser -u flip-ui -- env CAL_TEST_TMPDIR="$PWD/data" "./$test"
    done
fi
if [ -n "$lock" ]; then
    [ "$(LC_ALL=C stat -c '%u:%g %a %F' -- "$lock")" = '0:0 644 regular empty file' ] || { echo 'fixture lock changed' >&2; exit 1; }
    rm -f -- "$lock"
    echo 'fixture lock unchanged and removed'
fi
if [ -n "$root_phase" ]; then
    # find prints each entry with the directory in front: a name of newlines alone still leaves text (ls would not)
    left=$(find "$root_phase" -mindepth 1 -maxdepth 1 -print) ||
        { echo 'root fixture data could not be inspected' >&2; exit 1; }
    [ -z "$left" ] || { echo 'root fixture data was not cleaned' >&2; exit 1; }
    rmdir -- "$root_phase"
    echo 'root fixture directory empty and removed'
fi
left=$(find data -mindepth 1 -maxdepth 1 -print) || { echo 'fixture data could not be inspected' >&2; exit 1; }
[ -z "$left" ] || { echo 'fixture data was not cleaned' >&2; exit 1; }
echo 'private persistent fixture directory empty'
