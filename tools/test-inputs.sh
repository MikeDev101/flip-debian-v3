#!/bin/sh
# What host suites read that Git does not hold, and the tracked step that makes each one: the step build/build-all.sh
# runs, to the same path (pinned and checksummed fetches; the Android runtime from the stock super image).
#   tools/test-inputs.sh [NAME...]          make each missing input (default: all of them)
#   tools/test-inputs.sh --check [NAME...]  make nothing, only report
#   tools/test-inputs.sh --pairs            print "SUITE INPUT" for every suite that needs an input
# Prints one line per input still missing: what it is, the command that makes it, why it is not there. Exit status =
# their number. tools/test-all.sh runs it first, for the suites it is about to run, and runs none of the suites
# whose input is missing (it names them instead).
set -u
root=$(cd "$(dirname "$0")/.." && pwd); cd "$root" || exit 99

# name | what the suites read | ready when | made by (empty: not made here) | suites that cannot run without it
# A suite that reads an input is listed with it: a fresh clone without the stock super shows an omission as a failure.
table() { cat <<'EOF'
super|dump/super.img, the stock super image of a Flip 2 (not in Git; docs/FLASHING.md)|[ -r dump/super.img ]||py-multi_model
logo|dump/logo.img, the logo partition dumped from the same Flip 2 as the super: its power-off charging pictures, which build/extract-android-rt.sh reads next to the super (not in Git)|[ -r dump/logo.img ]||py-android_rt
gui|build/gui/lvgl and the interface build (build/gui/obj/liblvgl.a, build/gui/flip-ui)|[ -f build/gui/lvgl/lvgl.h ] && make -s -q -C build/gui|build/gui/fetch-lvgl.sh && make -s -C build/gui -j"$(nproc)"|py-clock_journeys py-bt_pairing_ui py-call_history_options py-film py-gui py-gui_video py-hotspot_ended_notice py-live_theme_refresh py-log_bounds py-menu_spacing_and_contacts py-message_tone py-multi_number_contact_editor py-session_ownership py-settings_store py-shared_text_contrast py-snapshot_inputs py-stored_file_options tests-alerts_ui tests-bubble_media tests-contacts_ui tests-draft_promotion_revision tests-elabel tests-legal_info tests-photo_zoom tests-ui_async_keys tests-ui_navigation tests-ui_time
sqlite|build/dl/sqlite: SQLite's header and static library, the phone's version, for flip-message-read|[ -s build/dl/sqlite/sqlite3.h ] && [ -s build/dl/sqlite/libsqlite3.a ]|build/fetch-sqlite.sh|tests-message_read
busybox|build/busybox.static|[ -s build/busybox.static ]|build/fetch-busybox.sh|py-busybox_deadline py-rescue_callers py-rescue_console
ffmpeg|build/tools/flip-ffmpeg|[ -x build/tools/flip-ffmpeg ]|tools/build-media.sh|py-gui py-gui_video py-index py-recorder py-session_ownership py-stream tests-gallery_thumbnails
bionic|the pinned AOSP 11 bionic headers (build/dl/bionic-headers)|tools/fetch-bionic-headers.sh --check|tools/fetch-bionic-headers.sh|py-radio_boot_milestone py-session_ownership tests-property_set_arm tests-vendor_log_floor_arm
carrierconfig|tools/telephony/carrierconfig/stock, the carrier settings of a phone's stock firmware (not in Git; docs/platform/vortex-v3/IMAGE.md)|[ -s tools/telephony/carrierconfig/stock/defaults.json ]||py-carrier_config py-dial_policy_publish py-install tests-carrier tests-carrier_runtime
android-rt|build/android-rt as build-all.sh leaves it|python3 -I tools/platform/android-rt/android-rt-check.py build/android-rt|build/extract-android-rt.sh && build/build-propshim.sh|py-android_rt py-radio_boot_milestone py-session_ownership tests-audio_call tests-property_set_arm tests-vendor_log_floor_arm
EOF
}

if [ "${1:-}" = --pairs ]; then
	table | while IFS='|' read -r name _ _ _ suites; do for s in $suites; do echo "$s $name"; done; done
	exit 0
fi
make=1; [ "${1:-}" != --check ] || { make=; shift; }
for n in "$@"; do table | cut -d'|' -f1 | grep -qx -- "$n" || { echo "test-inputs: no input named '$n'" >&2; exit 99; }; done
log=$(mktemp); trap 'rm -f "$log"' EXIT
exec 9<"$root/build" && flock 9   # one maker per tree: a second run waits, then finds the inputs ready
missing=0
while IFS='|' read -r name what ready maker _; do
	if [ $# -gt 0 ]; then case " $* " in *" $name "*) ;; *) continue ;; esac; fi
	sh -c "$ready" </dev/null >/dev/null 2>&1 && continue
	why="not there"
	if [ -n "$make" ] && [ -n "$maker" ]; then
		echo "test-inputs: making $name: $maker" >&2
		if sh -c "$maker" </dev/null >"$log" 2>&1; then
			sh -c "$ready" </dev/null >/dev/null 2>&1 && continue
			why="made, yet its check still fails (a damaged copy in the way?)"
		else why="making it failed: $(grep -v '^[[:space:]]*$' "$log" | tail -1)"; fi
	fi
	missing=$((missing + 1))
	echo "missing $name: $what; ${maker:+made by: $maker; }$why"
done <<EOF
$(table)
EOF
exit "$missing"
