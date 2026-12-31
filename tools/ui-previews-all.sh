#!/bin/bash
# All current UI previews, with synthetic fixtures and real ARM/LVGL rendering.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
P=$R/tools/ui-preview.sh
# A shard of tools/ui-previews-parallel.sh (FLIP_UI_PREVIEW_SHARD=K/N) runs this whole script, every fixture step in
# its order, and renders only its own captures (tools/ui-preview-owner.sh) into FLIP_UI_PREVIEW_OUT.
out=${FLIP_UI_PREVIEW_OUT:-$R/docs/ui}
if [ -n "${FLIP_UI_PREVIEW_SHARD:-}" ] && [ -n "${FLIP_UI_PREVIEW_SCREENS:-}" ]; then
    echo "ui-previews-all: a shard renders its part of the complete set; FLIP_UI_PREVIEW_SCREENS is for the serial run" >&2
    exit 2
fi
work=$(mktemp -d)
radio_pid=
finished=
export FLIP_UI_PREVIEW_FAILURES="$work/failed-captures"; : > "$FLIP_UI_PREVIEW_FAILURES"   # see tools/ui-preview.sh
trap 'if [ -n "$radio_pid" ]; then kill "$radio_pid" 2>/dev/null || true; wait "$radio_pid" 2>/dev/null || true; fi
      [ -n "$finished" ] || echo "CAPTURES INCOMPLETE: tools/ui-previews-all.sh stopped before its end; every capture after this point is stale" >&2
      rm -rf "$work"' EXIT
python3 "$R/tools/ui-preview-fixtures.py" "$work"
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts"
# Isolated fixture variants: commands may replace mock leaves without changing later scenes' source bytes.
isolated_mock() (
 preview_mock=$(mktemp -d "$work/preview-mock.XXXXXX")
 trap 'rm -rf -- "$preview_mock"' EXIT
 cp -a "$FLIPUI_MOCK/." "$preview_mock/"
 export FLIPUI_MOCK="$preview_mock"
 "$@"
)
mock_value() {
 case "$1" in ''|.|..|*/*) echo 'invalid mock leaf' >&2; return 2;; esac
 rm -f -- "$FLIPUI_MOCK/$1"       # never follow a copied absolute or relative symlink
 printf '%s' "$2" > "$FLIPUI_MOCK/$1"
}
export FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
export FLIP_T9_DICT="$R/build/rootfs-overlay/usr/share/flip/t9-en.tsv"
export FLIP_NANP_DB="$R/tools/ux/nanp/nanp.bin"      # caller places (the phone has it in /usr/share/flip)
[ -n "${FLIP_UI_FROZEN:-}" ] || make -s -C "$R/build/gui" -j4     # frozen: built once before the shards started
cp "$R/build/gui/flip-ui" "$work/flip-ui"
export FLIP_UI_PREVIEW_BINARY="$work/flip-ui"
export FLIP_MESSAGE_TONES="$work/tones/notifications"     # synthetic stock names (ui-preview-fixtures.py)
export FLIP_REGULATORY="$work/regulatory"               # the E-Label's pictograms: synthetic (ui-preview-fixtures.py)
export FLIP_LEGAL_DOCS="$work/legal"                     # Legal info's licences: synthetic (ui-preview-fixtures.py)
cc -DFLIP_RILD_HOST_TEST -O2 -Wall -Wextra -Werror -pthread -o "$work/rild" \
    "$R/build/tools/flip-rild.c" "$R/tools/telephony/signal/signal_level.c" "$R/tools/telephony/signal/data_registration.c" "$R/tools/telephony/sar/wifi_sar.c"
printf 'lte_rsrp -115 -105 -95 -85\nlte_params 1\nlte_boost 6\nlte_range 600 1199\n' > "$work/signal.conf"
FLIP_MODEM_SOCK="$work/radio" FLIP_DEVICE_DIR="$work/device" FLIP_SIGNAL_CONFIG="$work/signal.conf" \
    FLIP_SMS_INBOX="$work/inbox" "$work/rild" >/dev/null 2>&1 & radio_pid=$!
python3 "$R/tools/ui-preview-signal.py" "$work/radio"
export FLIPUI_MODEM_STATUS="$work/radio.status"
export FLIPUI_CAMERA_FRAME="$work/camera.bgra"
export FLIP_CAMERA_PHOTO_DIR="$work/gallery" FLIP_MEDIA_CACHE="$work/cache" FLIPUI_GALLERY_TOKEN=99999999999999999999999999999999
export FLIP_CONTACT_PHOTOS="$work/no-contact-photos"     # no contact has a photo unless a capture gives one
export FLIP_MEDIA_ROOT="$work/media"                 # its .favourites: three synthetic photos (fixtures)
"$P" 01-idle "" 3
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",284-page-unavailable,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",285-page-unavailable-dark,"* ]]; then
    "$R/tools/build-ui-fixture.sh" "$R/tests/ui_page_push_failure_device.c" "$work/page-failure" \
        --wrap=calloc --wrap=lv_group_create --wrap=lv_obj_create
    FLIP_PAGE_PUSH_PREVIEW=1 FLIP_UI_PREVIEW_BINARY="$work/page-failure" "$P" 284-page-unavailable "" 3
    FLIP_PAGE_PUSH_PREVIEW=1 FLIPUI_THEME=dark FLIP_UI_PREVIEW_BINARY="$work/page-failure" "$P" 285-page-unavailable-dark "" 3
fi
cp "$work/mock/wpa_cli" "$work/mock/wifi-status.saved"
printf 'wpa_state=DISCONNECTED\n' > "$work/mock/wpa_cli"
"$P" 191-home-wifi-disconnected "" 3
cp "$work/mock/wifi-status.saved" "$work/mock/wpa_cli"
# VoLTE in the status bar: the radio's IMS registration (/run/flip-device/volte), a handset with HD beside the signal
mkdir -p "$work/volte-device"; printf '1\n' > "$work/volte-device/volte"
FLIP_DEVICE_DIR="$work/volte-device" "$P" 1096-home-volte "" 3
FLIP_DEVICE_DIR="$work/volte-device" FLIPUI_THEME=dark "$P" 1097-home-volte-dark "" 3
# VoWiFi in its place: IMS over Wi-Fi (/run/flip-device/vowifi, the modem's handover report), a handset with waves
mkdir -p "$work/vowifi-device"; printf '1\n' > "$work/vowifi-device/volte"; printf '1\n' > "$work/vowifi-device/vowifi"
# lit by the Wi-Fi link's quality (-62 dBm: the dot and both waves); the signal's bars stay the cellular ones
FLIP_DEVICE_DIR="$work/vowifi-device" FLIPUI_WIFI_RSSI=-62 "$P" 1120-home-vowifi "" 3
FLIP_DEVICE_DIR="$work/vowifi-device" FLIPUI_WIFI_RSSI=-62 FLIPUI_THEME=dark "$P" 1121-home-vowifi-dark "" 3
# Roaming (R beside the bars), mobile data on but refused (! over the tallest bar), and every mark at once (still clear of the clock)
printf '%s 1 5 7 99 3\n' "$radio_pid" > "$work/roaming.status"; printf '%s 1 1 7 99 3\n' "$radio_pid" > "$work/registered.status"
printf 'unavailable\n' > "$work/data-refused"; printf '2\n' > "$work/voicemail-crowded"
mkdir -p "$work/crowded-device" "$work/crowded-settings" "$work/data-off"; printf '0\n' > "$work/data-off/mobile_data"; printf '0\n' > "$work/crowded-settings/ringer_mode"
for flag in volte vowifi tether; do printf '1\n' > "$work/crowded-device/$flag"; done
for theme in light dark; do
    suffix=; dark=0; [ "$theme" = light ] || { suffix=-dark; dark=1; }
    FLIPUI_MODEM_STATUS="$work/roaming.status" FLIPUI_THEME="$theme" "$P" "$((1146 + dark))-home-roaming$suffix" "" 3
    FLIPUI_MODEM_STATUS="$work/registered.status" FLIP_MOBILE_REPORT="$work/data-refused" FLIPUI_THEME="$theme" \
        "$P" "$((1148 + dark))-home-data-refused$suffix" "" 3
    # Mobile data off: the bars without the network type
    FLIPUI_MODEM_STATUS="$work/registered.status" FLIP_SETTINGS_DIR="$work/data-off" FLIP_DEVICE_DIR="$work/volte-device" FLIPUI_THEME="$theme" \
        "$P" "$((1152 + dark))-home-data-off$suffix" "" 3
    FLIPUI_MODEM_STATUS="$work/roaming.status" FLIP_MOBILE_REPORT="$work/data-refused" FLIP_DEVICE_DIR="$work/crowded-device" \
        FLIP_SETTINGS_DIR="$work/crowded-settings" FLIP_VOICEMAIL_STATE="$work/voicemail-crowded" FLIPUI_WIFI_RSSI=-50 \
        FLIPUI_BATTERY="0:100:Charging" FLIPUI_THEME="$theme" "$P" "$((1150 + dark))-home-status-crowded$suffix" "4100=1:300" 3
done
# Bluetooth beside Wi-Fi: grey with nothing connected, white with a device (busy blinks between the two); weak Wi-Fi
FLIPUI_BLUETOOTH=on FLIPUI_WIFI_RSSI=-83 "$P" 1118-home-bluetooth-on "" 3
FLIPUI_BLUETOOTH=connected FLIPUI_WIFI_RSSI=-70 "$P" 1119-home-bluetooth-connected "" 3
"$P" 02-apps "28" 3
FLIPUI_THEME=dark "$P" 280-apps-dark "28" 3
"$P" 819-apps-calculator "28:900,105:400,3" 4   # the Menu's second page: Music, Calculator, Note
# The Menu (docs/ui/menu.md): pages of nine with dots, Options, Move, Hidden apps, List view, Reset
FLIPUI_THEME=dark "$P" 849-menu-page-2-dark "28:900,105:400,3" 4
"$P" 850-menu-options "28:900,139" 4
"$P" 851-menu-move "28:900,139:500,28:700,106" 5
FLIPUI_THEME=dark "$P" 852-menu-move-dark "28:900,139:500,28:700,106" 5
mkdir -p "$work/menu-hidden" "$work/menu-list"; printf 'layout=grid\norder=\nhidden=Terminal,Note\n' > "$work/menu-hidden/menu"
printf 'layout=list\n' > "$work/menu-list/menu"
FLIP_SETTINGS_DIR="$work/menu-hidden" "$P" 853-menu-hidden-apps "28:900,139:500,108,108,28:700" 5
FLIP_SETTINGS_DIR="$work/menu-hidden" "$P" 854-menu-options-customised "28:900,139" 4
FLIP_SETTINGS_DIR="$work/menu-list" "$P" 855-menu-list "28:900,108,108" 4
FLIP_SETTINGS_DIR="$work/menu-list" FLIPUI_THEME=dark "$P" 856-menu-list-dark "28:900,108,108" 4
FLIP_SETTINGS_DIR="$work/menu-list" "$P" 857-menu-reset "28:900,139:500,108,108,108,28:700" 5
"$P" 03-wifi "28,7,28,28,108,108,28" 4
cp "$work/mock/flip-message.threads-ui" "$work/mock/threads.single"
printf '%064d\t%032d\tRead\tNov 15\t+15550100109\tSee you tomorrow\n' 2 3 >> "$work/mock/flip-message.threads-ui"
"$P" 04-messages "30" 3
# Messages list: a conversation's Options (New, Mark all messages as read, Delete thread) and its question (G4).
"$P" 314-messages-options "30:400,139" 3
FLIPUI_THEME=dark "$P" 315-messages-options-dark "30:400,139" 3
"$P" 316-messages-delete-thread "30:400,139:400,108,108,108,108,28" 3   # New, Call, Mark all read, Select, Delete
FLIPUI_THEME=dark "$P" 317-messages-delete-thread-dark "30:400,139:400,108,108,108,108,28" 3
# Select (stock "Select thread") on the shared multi-select: the conversation ticked; its Options (Select all, Delete)
"$P" 833-messages-select "30:400,139:400,108,108,108:300,28:1500,28:600" 6
FLIPUI_THEME=dark "$P" 834-messages-select-dark "30:400,139:400,108,108,108:300,28:1500,28:600" 6
"$P" 835-messages-select-options "30:400,139:400,108,108,108:300,28:1500,28:600,139" 7
"$P" 756-messages-options "30:400,139:400" 3
"$P" 757-conversation-search "30:400,28:1500,8,5,7:1500" 4           # type in a conversation: its messages that match
FLIPUI_THEME=dark "$P" 758-conversation-search-dark "30:400,28:1500,8,5,7:1500" 4
"$P" 759-conversation-search-none "30:400,28:1500,3,3,3:1500" 4
# A message that did not go (stock "Not sent"), light and dark.
cp "$work/mock/flip-message.thread-ui" "$work/thread.sent"; sed -i '1s/\toutgoing\tDelivered\t/\toutgoing\tFailed\t/' "$work/mock/flip-message.thread-ui"
"$P" 768-conversation-not-sent "30:400,28:1500,103:400" 4
FLIPUI_THEME=dark "$P" 769-conversation-not-sent-dark "30:400,28:1500,103:400" 4
sed -i '1s/\tSee you at the park\.$/\tOk/' "$work/mock/flip-message.thread-ui"
"$P" 770-conversation-not-sent-short "30:400,28:1500,103:400" 4
# A send that failed once the store took it: the composer closes as stock's, "Not sent"; the conversation
# holds it as Failed with Resend
[ -e "$work/mock/flip-message.send" ] && cp "$work/mock/flip-message.send" "$work/send.saved"
printf '#exit 1\nFAILED\nSTORED\n' > "$work/mock/flip-message.send"
"$P" 1050-message-not-sent-closed "30:400,139:400,28:1200,28:1500" 4
FLIPUI_THEME=dark "$P" 1051-message-not-sent-closed-dark "30:400,139:400,28:1200,28:1500" 4
if [ -e "$work/send.saved" ]; then mv "$work/send.saved" "$work/mock/flip-message.send"; else rm -f "$work/mock/flip-message.send"; fi
sed -i '1s/\tFailed\t/\tSending 1\/2\t/' "$work/mock/flip-message.thread-ui"
"$P" 775-conversation-sending "30:400,28:1500,103:400" 4           # stock "Sending..." while its parts go
sed -i '1s/\tSending 1\/2\t/\tFailed\t/' "$work/mock/flip-message.thread-ui"
cp "$work/mock/flip-message.show-ui" "$work/show.saved"           # the message view reads the failed message
{ head -1 "$work/mock/flip-message.thread-ui"; printf '%s\tmeta\tmessage\t0\t0\t\n' "$(head -1 "$work/mock/flip-message.thread-ui" | cut -f1)"; } > "$work/mock/flip-message.show-ui"
"$P" 771-message-resend "30:400,28:1500,103:400,139:1200" 5               # its Options: Resend first (stock menu_resend)
FLIPUI_THEME=dark "$P" 772-message-resend-dark "30:400,28:1500,103:400,139:1200" 5
cp "$work/show.saved" "$work/mock/flip-message.show-ui"
# Forward a picture message: its text and both attachments in a new message (stock menu_forward).
"$P" 773-message-forward "30:400,28:1500,139:1200,108,108,28:2500,48:1500" 9
FLIPUI_THEME=dark "$P" 774-message-forward-dark "30:400,28:1500,139:1200,108,108,28:2500,48:1500" 9
cp "$work/thread.sent" "$work/mock/flip-message.thread-ui"
FLIPUI_THEME=dark "$P" 232-messages-dark "30,108" 3
# A conversation with unsent work: stock's ", Draft" after the name (read and unread).
printf '%064d\t%032d\tDraft\tNov 14\t+15550100110\tRunning late, start without me\n' 4 5 >> "$work/mock/flip-message.threads-ui"
sed -i '1s/\tUnread\t/\tUnread Draft\t/' "$work/mock/flip-message.threads-ui"
"$P" 766-messages-draft "30" 3
FLIPUI_THEME=dark "$P" 767-messages-draft-dark "30" 3
mv "$work/mock/threads.single" "$work/mock/flip-message.threads-ui"
"$P" 05-settings "28,7,28" 3
FLIPUI_THEME=dark "$P" 930-settings-dark "28,7,28" 3
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"live-appearance-"* ]]; then
 theme_keys="28:500,7:300,28:800,108:150,108:150,108:150,108:150,108:150,28:800,108:200,108:300,28:550"
 theme_preview=(bwrap --ro-bind / / --tmpfs /etc --dir /etc/flip --tmpfs /run --dev /dev --proc /proc
     --bind "$work" "$work" --bind "$out" "$out" --unshare-net --die-with-parent)
 TMPDIR="$work" "${theme_preview[@]}" "$P" 251-live-appearance-dark "$theme_keys,108:300,28:900,158:700" 8
 FLIPUI_THEME=dark TMPDIR="$work" "${theme_preview[@]}" "$P" 252-live-appearance-light "$theme_keys,103:300,28:900,158:700" 8
fi
"$P" 200-settings-search-restored "28,7,28,108=1:2400,108=0:350,2:300,48" 6
FLIPUI_THEME=dark "$P" 201-settings-search-restored-dark "28,7,28,108=1:2400,108=0:350,2:300,48" 6
"$P" 178-held-settings-end "28,7,28,108=1:2400,108=0" 5
FLIPUI_THEME=dark "$P" 179-held-settings-end-dark "28,7,28,108=1:2400,108=0" 5
"$P" 06-wifi-password "28,7,28,28,108,108,28:700,108,28" 5
"$P" 07-dialer "2,6,6,6,11,2,11,11" 4
# A long number in the size it fits in (stock's dial pad shrinks its digits): 14 digits, and 20
"$P" 918-dialer-long-number "2:90,3:90,3:90,3:90,6:90,6:90,6:90,11:90,2:90,11:90,11:90,2:90,3:90,4:400" 4
"$P" 919-dialer-longer-number "11:90,2:90,2:90,5:90,5:90,2:90,6:90,6:90,6:90,11:90,2:90,11:90,11:90,2:90,3:90,4:90,5:90,6:90,7:90,8:400" 4
# Smart dial (docs/ui/smart-dial.md): 07 above shows the contacts for the digits typed; here dark, and a name
# spelled on the keypad with its row focused
FLIPUI_THEME=dark "$P" 904-dialer-matches-dark "2,6,6,6,11,2,11,11" 4
"$P" 905-dialer-match-focused "3:300,6:300,4:300,10:600,108:500" 4
"$P" 08-sms-compose "30:400,139:400,28" 3
FLIPUI_THEME=dark "$P" 931-sms-compose-dark "30:400,139:400,28" 3
cp "$work/mock/flip-message.draft-ui" "$work/mock/draft.prefix-saved"
: > "$work/mock/flip-message.draft-ui"
compose_prefix="30:400,139:400,28:600,11=1:650,11=0:120,2:100,6:100,6:100"
"$P" 335-message-recipient-prefix "$compose_prefix" 5
FLIPUI_THEME=dark "$P" 336-message-recipient-prefix-dark "$compose_prefix" 5
# the composer's counter (stock's rule): a text in its second part, light and dark
printf 'new\t+15550100100\t%s\t\t\t\n' "$(python3 -c 'print(" ".join(["Running late, the train stopped between stations again."] * 3))')" > "$work/mock/flip-message.draft-ui"
"$P" 924-compose-counter "30:400,139:400,28:900,108:500" 4
FLIPUI_THEME=dark "$P" 925-compose-counter-dark "30:400,139:400,28:900,108:500" 4
mv "$work/mock/draft.prefix-saved" "$work/mock/flip-message.draft-ui"
# a draft the store refuses (storage full: found on the phone 2026-11-24, storage_exhausted) is said on closing
printf '#exit 1\n' > "$work/mock/flip-message.draft-save"
"$P" 1011-draft-not-saved "30:400,139:400,28:600,2:100,6:100,158:300" 3
FLIPUI_THEME=dark "$P" 1012-draft-not-saved-dark "30:400,139:400,28:600,2:100,6:100,158:300" 3
rm -f "$work/mock/flip-message.draft-save"
# Copy and Paste: a field's Options once its number is copied (Copy, Paste), the outcome, and a received
# message's Copy text, light and dark. A new contact, its number typed: 555 0100.
copy_number="138:250,139:250,28:350,108:250,6:120,6:120,6:120,11:120,2:120,11:120,11:120,139:400"   # ... and Options
"$P" 1013-field-options-copy-paste "$copy_number,28:2800,139:400" 7   # Copy; once "Copied" has gone, Options again
FLIPUI_THEME=dark "$P" 1014-field-options-copy-paste-dark "$copy_number,28:2800,139:400" 7
"$P" 1015-field-copied "$copy_number,28:300" 4
FLIPUI_THEME=dark "$P" 1016-field-copied-dark "$copy_number,28:300" 4
"$P" 1017-message-copy-text "30:400,28:1500,139:1200,108,108,108" 5     # Reply, Call, Forward, Copy text
FLIPUI_THEME=dark "$P" 1018-message-copy-text-dark "30:400,28:1500,139:1200,108,108,108" 5
(sleep 2; printf '%s +FLIPCALL: 4,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 09-incoming-call "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 4,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 932-incoming-call-dark "" 4
wait "$producer"; : > "$work/events"
# A caller that is no contact: the number and, under it, where it is from (a fictional line of a real area code)
for theme in light dark; do
 name=900-incoming-call-place; [ $theme = light ] || name=901-incoming-call-place-dark
 mkdir -p "$work/place-device"; printf '311\n' > "$work/place-device/serving-mcc"
 (sleep 2; printf '%s +FLIPCALL: 4,1,1,"+12125550100"\n' "$(date +%s)" >> "$work/events") & producer=$!
 FLIPUI_THEME=$theme FLIP_DEVICE_DIR="$work/place-device" "$P" "$name" "" 4
 wait "$producer"; : > "$work/events"
done
# A caller that is no contact, named by the network (CNAP): that name, the number under it (fictional name and number)
for theme in light dark; do
 name=902-incoming-call-network-name; [ $theme = light ] || name=903-incoming-call-network-name-dark
 (sleep 2; printf '%s +FLIPCALL: 4,1,1,"+12125550100","EXAMPLE CALLER"\n' "$(date +%s)" >> "$work/events") & producer=$!
 FLIPUI_THEME=$theme "$P" "$name" "" 4
 wait "$producer"; : > "$work/events"
done
# Call history > Details of a call from such a number: the Location row. The call is put at the head of the log's
# stand-in for these two captures only.
cp "$work/mock/flip-call-log.list-ui" "$work/call-log.kept"
python3 - "$work/mock/flip-call-log.list-ui" <<'PY'
import sys
path = sys.argv[1]; rows = open(path).read()
first = rows.splitlines()[0].split("\t"); first[0], first[4] = "f" * 32, "+12125550100"
open(path, "w").write("\t".join(first) + "\n" + rows)
PY
FLIP_DEVICE_DIR="$work/place-device" "$P" 902-call-details-place "231:1200,139:1500,139:900,108,108,108,28:900" 7
FLIPUI_THEME=dark FLIP_DEVICE_DIR="$work/place-device" "$P" 903-call-details-place-dark "231:1200,139:1500,139:900,108,108,108,28:900" 7
mv "$work/call-log.kept" "$work/mock/flip-call-log.list-ui"
"$P" 10-new-sms "139" 3
"$P" 11-settings-network "28,7,28,28" 3
FLIPUI_THEME=dark "$P" 337-settings-network-dark "28,7,28,28" 3
"$P" 12-settings-notifications "28,7,28,108,108,108,108,28" 3
ringtone_keys="28,7,28,108,108,108,28,108,28"                 # Settings, Sound & vibration, Ringtone
mkdir -p "$work/sound-prefs"
FLIP_SETTINGS_DIR="$work/sound-prefs" "$P" 245-ringtone-picker "$ringtone_keys" 4
FLIPUI_THEME=dark FLIP_SETTINGS_DIR="$work/sound-prefs" "$P" 246-ringtone-picker-dark "$ringtone_keys" 4
message_tone_keys="28,7,28,108,108,108,28,108,108,108,28"         # Settings, Sound & vibration, Message tone (default Success)
FLIP_SETTINGS_DIR="$work/sound-prefs" "$P" 736-message-tone-picker "$message_tone_keys" 4
FLIPUI_THEME=dark FLIP_SETTINGS_DIR="$work/sound-prefs" "$P" 737-message-tone-picker-dark "$message_tone_keys" 4
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"ringtone-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_ringtone_device.c" "$work/ringtone-preview"
 export FLIPUI_JOB_LOG="$work/ringtone-jobs" FLIP_SETTINGS_DIR="$work/sound-prefs"
 RINGTONE_PREVIEW=rotary FLIPUI_MOCK_DELAY_MS=4000 FLIP_UI_PREVIEW_BINARY="$work/ringtone-preview" "$P" 247-ringtone-preview "" 2
 FLIPUI_THEME=dark RINGTONE_PREVIEW=kitchen FLIPUI_MOCK_DELAY_MS=4000 FLIP_UI_PREVIEW_BINARY="$work/ringtone-preview" "$P" 248-ringtone-preview-dark "" 2
 RINGTONE_PREVIEW=off FLIP_UI_PREVIEW_BINARY="$work/ringtone-preview" "$P" 249-ringtone-off "" 2
 RINGTONE_PREVIEW=failure FLIP_UI_PREVIEW_BINARY="$work/ringtone-preview" "$P" 250-ringtone-save-failed "" 1
 unset FLIPUI_JOB_LOG FLIP_SETTINGS_DIR
fi
# the person's own sounds and the system's switches (docs/ui/sounds.md): two added sounds; none in every other capture
sound_page="28,7,28,108,108,108,28"
mkdir -p "$work/my-sounds" "$work/no-sounds"
for n in 10:Doorbell 11:Harbour; do echo "${n#*:}" > "$work/my-sounds/${n%:*}.name"; : > "$work/my-sounds/${n%:*}.wav"; done
for dark in 0 1; do
 suffix=; [ $dark = 0 ] || { suffix=-dark; export FLIPUI_THEME=dark; }
 FLIP_TONES_DIR="$work/my-sounds" "$P" $((1242 + dark))-my-sounds$suffix "$sound_page,108,108,108,108,108,28" 4
 FLIP_TONES_DIR="$work/no-sounds" "$P" $((1244 + dark))-my-sounds-empty$suffix "$sound_page,108,108,108,108,108,28" 4
 FLIP_TONES_DIR="$work/my-sounds" "$P" $((1246 + dark))-my-sounds-remove$suffix "$sound_page,108,108,108,108,108,28,28" 4
 "$P" $((1248 + dark))-settings-system-sounds$suffix "$sound_page,108,108,108,108,108,108,28" 4
 FLIP_TONES_DIR="$work/my-sounds" FLIP_SETTINGS_DIR="$work/sound-prefs" "$P" $((1250 + dark))-ringtone-add-sound$suffix "$ringtone_keys,108,108,108,108,108" 5
done
unset FLIPUI_THEME
"$P" 13-call-history "231,139" 3
FLIPUI_THEME=dark "$P" 933-call-history-dark "231,139" 3
# grouped calls (docs/ui/call-history-groups.md, stock's CallLogGroupBuilder): three calls of one number are one row
# with "(3)" beside its time; its Details list each call; Delete asks for the three
cp "$work/mock/flip-call-log.list-ui" "$work/call-log.grouped-saved"
printf '%s\tincoming\tMissed\t10:18 AM\t+15550100100\t\n%s\tincoming\tReceived\t9:40 AM\t+15550100100\t65\n%s\toutgoing\tOutgoing\tYesterday\t5550100100\t12\n%s\tincoming\tReceived\tNov 18\t+15550100101\t30\n' \
  a1000000000000000000000000000000 a2000000000000000000000000000000 a3000000000000000000000000000000 b1000000000000000000000000000000 > "$work/mock/flip-call-log.list-ui"
"$P" 956-call-history-grouped "231,139" 3
FLIPUI_THEME=dark "$P" 957-call-history-grouped-dark "231,139" 3
"$P" 958-call-history-group-details "231,139:1500,139:900,108,108,28:900" 5
"$P" 959-call-history-group-delete "231,139:1500,139:900,108,108,108,108,108,28:900" 5
mv "$work/call-log.grouped-saved" "$work/mock/flip-call-log.list-ui"
# Call history Options (Call, Send message, Add to contacts for a number without a contact, Details, Select, Block number, Delete,
# Delete all), the answered call's Details and the delete confirmation; light and dark.
for n in 0 1; do
 theme=light; suffix=; [ $n = 1 ] && theme=dark && suffix=-dark
 FLIPUI_THEME=$theme "$P" "$((738 + n))-call-history-options$suffix" "231,139,108,108,139" 3   # a number with no contact
 # a blocked call: its mark in the list, and the way to unblock its number
 mkdir -p "$work/filter"; rm -f "$work"/filter/call_filter*; printf '+15550100177\n' > "$work/filter/blocked_numbers"
 cp "$work/mock/flip-call-log.list-ui" "$work/call-log.kept"
 { printf '%032d\tincoming\tBlocked\t11:02 AM\t+15550100177\t\n' 9; cat "$work/call-log.kept"; } > "$work/mock/flip-call-log.list-ui"
 FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME=$theme "$P" "$((1292 + n))-call-history-blocked$suffix" "231,139:900" 4
 FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME=$theme "$P" "$((1294 + n))-call-history-unblock$suffix" "231,139:900,139:600,108:200,108:200,108:200,108:200,108:200" 6
 mv "$work/call-log.kept" "$work/mock/flip-call-log.list-ui"
 FLIPUI_THEME=$theme "$P" "$((740 + n))-call-history-details$suffix" "231,139,108,139,108,108,28" 3
 FLIPUI_THEME=$theme "$P" "$((742 + n))-call-history-delete$suffix" "231,139,108,139,108,108,108,108,108,28" 4
done
# Select (stock GcsDialer) on the shared multi-select: a call ticked, then its Options (Select all, Delete)
"$P" 836-call-history-select "231:1200,139:1500,139:900,108,108,108:300,28:1500,28:600" 8
FLIPUI_THEME=dark "$P" 837-call-history-select-dark "231:1200,139:1500,139:900,108,108,108:300,28:1500,28:600" 8
"$P" 838-call-history-select-options "231:1200,139:1500,139:900,108,108,108:300,28:1500,28:600,139" 9
"$P" 14-conversation "30:400,28" 3
# dark right here, with the same media fixtures as the light one (further down the photo's stand-in is another
# file and the inline picture came out as an empty box: review A1 of 2026-11-17 was this capture, not the phone)
FLIPUI_THEME=dark "$P" 54-conversation-dark "30:400,28" 3
"$P" 15-message "30:400,28:400,139" 3
FLIPUI_THEME=dark "$P" 934-message-dark "30:400,28:400,139" 3
"$P" 16-message-attachments "30:400,28:400,139:400,108,108,108,108,108,28" 4   # Reply, Call, Forward, Copy text, Select text, Attachments
FLIPUI_THEME=dark "$P" 935-message-attachments-dark "30:400,28:400,139:400,108,108,108,108,108,28" 4
"$P" 17-image-viewer "30:400,28:400,28" 5
"$P" 33-image-zoom "30:400,28:400,28:400,28" 5
"$P" 18-draft-attachments "30:400,139:400,28:400,139,108,108,108,108,28" 5
"$P" 19-contacts "138" 3
FLIPUI_THEME=dark "$P" 745-contacts-dark "138" 3
"$P" 20-contact-detail "138,28" 3
FLIPUI_THEME=dark "$P" 746-contact-detail-dark "138,28" 3
contact_edit="138:250,28:250,139:250,108:250,108:250,28:350"   # Options: Send message, Share, Edit
contact_new="138:250,139:250,28:350"
contact_invalid="138:250,139:250,28:250,3:250,108:100,11=1:650,11=0:150,28:100"
printf 'FLIPCONTACTS 1\nN 2\nC 1\t0\tAlex Rivera\talex@example.invalid\t\tm:+15550100100|w:+15550100200\n' > "$work/editor-two"
printf 'FLIPCONTACTS 1\nN 2\nC 1\t0\tJordan Lee\tjordan@example.invalid\t\tm:+15550100601|h:+15550100602|w:+15550100603|o:+15550100604|m:+15550100605|w:+15550100606\n' > "$work/editor-six"
printf 'FLIPCONTACTS 1\nN 2\nC 1\t0\tMorgan Lee\tmorgan@example.invalid\t\t\n' > "$work/editor-email"
# a contact with two numbers: each with its kind under it
FLIP_CONTACTS="$work/editor-two" "$P" 908-contact-two-numbers "138:250,28:400" 3
FLIP_CONTACTS="$work/editor-two" FLIPUI_THEME=dark "$P" 909-contact-two-numbers-dark "138:250,28:400" 3
FLIP_CONTACTS="$work/editor-two" "$P" 21-contact-edit "$contact_edit" 3
FLIP_CONTACTS="$work/editor-two" FLIPUI_THEME=dark "$P" 326-contact-edit-dark "$contact_edit" 3
contact_end="$contact_edit,108:200,108:200,108:200,108:200,108:200,108:200,108:200"
FLIP_CONTACTS="$work/editor-six" "$P" 327-contact-edit-last-number "$contact_end" 5
FLIP_CONTACTS="$work/editor-six" FLIPUI_THEME=dark "$P" 328-contact-edit-last-number-dark "$contact_end" 5
FLIP_CONTACTS="$work/editor-two" "$P" 329-contact-new "$contact_new" 3
FLIP_CONTACTS="$work/editor-two" FLIPUI_THEME=dark "$P" 330-contact-new-dark "$contact_new" 3
FLIP_CONTACTS="$work/editor-two" "$P" 331-contact-invalid-number "$contact_invalid" 4
FLIP_CONTACTS="$work/editor-two" FLIPUI_THEME=dark "$P" 332-contact-invalid-number-dark "$contact_invalid" 4
contact_edit_no_number="138:250,28:250,139:250,108:250,28:350"   # no number, no Send message: Share, Edit
FLIP_CONTACTS="$work/editor-email" "$P" 333-contact-edit-email-only "$contact_edit_no_number,108,108" 4
FLIP_CONTACTS="$work/editor-email" FLIPUI_THEME=dark "$P" 334-contact-edit-email-only-dark "$contact_edit_no_number,108,108" 4
"$P" 22-contact-delete "138,28,139,108,108,108,108,108,28" 3   # Send message, Share, Edit, Set ringtone, Route to voicemail, Delete
"$P" 23-contact-search "138,3,6,4,10" 3
"$P" 212-speed-dial "28,7,28,3,3,6,6,28:900,108:200,28" 5   # Settings: "call" typed, Calls, Speed dial
FLIPUI_THEME=dark "$P" 213-speed-dial-dark "28,7,28,3,3,6,6,28:900,108:200,28" 5
"$P" 214-speed-dial-assign "3=1:650,3=0" 3
FLIPUI_THEME=dark "$P" 215-speed-dial-assign-dark "3=1:650,3=0" 3
"$P" 216-contacts-return "138,108,28,158" 4
FLIPUI_THEME=dark "$P" 217-contacts-return-dark "138,108,28,158" 4
"$P" 218-contacts-no-match-options "138,2,139" 3
FLIPUI_THEME=dark "$P" 219-contacts-no-match-options-dark "138,2,139" 3
"$P" 24-files "28,6,28" 3
"$P" 25-files-phone "28,6,28,28" 3
# A voice note opened from Files: Options (Share, Details, Delete), not Save; the menu and the confirmation.
voice_keys="28,6,28,28,108,108,108,108,28:900"
"$P" 748-files-voice-note "$voice_keys" 4
"$P" 749-files-voice-note-options "$voice_keys,139" 4
FLIPUI_THEME=dark "$P" 750-files-voice-note-options-dark "$voice_keys,139" 4
"$P" 751-files-voice-note-delete "$voice_keys,139:400,108,108,28:600" 5
"$P" 26-vcard-import "28,6,28,28,28" 3
FLIPUI_THEME=dark "$P" 220-vcard-import-dark "28,6,28,28,28" 3
"$P" 27-contact-import-picker "138,139,108,28,28" 3
# This scene is the idle clock, with no pending message/call card; preserve the shared defaults for later scenes.
preview_outer_clock() {
 mock_value flip-message.unread-count $'0\n'
 mock_value flip-call-log.count $'0\n'
 mock_value flip-call-log.missed-newest $'0\t\t0\t\n'
 mock_value flip-message.notifications-ui ''
 "$P" 28-outer-clock "252=1" 3
}
isolated_mock preview_outer_clock
(sleep 2; printf '%s +FLIPCALL: 4,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 29-outer-incoming "252=1" 4
wait "$producer"; : > "$work/events"
cp "$work/mock/flip-media.prepare-audio" "$work/mock/flip-media.prepare"
"$P" 30-voice-note-viewer "30:400,28:400,139:400,108,108,108,108,108,28:400,108,28" 5
python3 "$R/tools/ui-preview-signal.py" "$work/radio" 80 4
"$P" 31-signal-full "" 3
python3 "$R/tools/ui-preview-signal.py" "$work/radio" 130 0
"$P" 32-signal-weak "" 3
"$P" 34-alert-settings "28,7,28,108,108,108,108,28,108,108,108,28" 4               # Settings, Notifications, Emergency alerts
FLIPUI_THEME=dark "$P" 936-alert-settings-dark "28,7,28,108,108,108,108,28,108,108,108,28" 4               # Settings, Notifications, Emergency alerts
cp "$work/mock/flip-alert.snapshot-demo" "$work/mock/flip-alert.snapshot-ui"
"$P" 35-emergency-alert "" 4
FLIPUI_THEME=dark "$P" 937-emergency-alert-dark "" 4
"$P" 36-outer-alert "252=1" 4
"$P" 37-alert-history "28:1600,139:400,28" 5
FLIPUI_THEME=dark "$P" 747-alert-history-dark "28:1600,139:400,28" 5
"$P" 753-alert-options "28:1600,139:400,28:900,139:600" 5          # stock FPWea history menu: Delete, Delete all
FLIPUI_THEME=dark "$P" 754-alert-options-dark "28:1600,139:400,28:900,139:600" 5
"$P" 755-alert-delete "28:1600,139:400,28:900,139:600,28:600" 5
"$P" 38-alert-details "28:1600,139:400,28:400,28" 5
FLIPUI_THEME=dark "$P" 910-alert-details-dark "28:1600,139:400,28:400,28" 5      # the red title bar in the dark appearance too
python3 - "$work/mock" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
row=(p/'flip-alert.show-ui').read_text().rstrip('\n').split('\t')
row[5]='TEST warning. '+''.join(f'Area {i}: avoid flooded roads and stay indoors until the warning expires. ' for i in range(1,9))+'End of test.'
(p/'flip-alert.snapshot-ui').write_text('1\n'+'\t'.join(row)+'\n')
PY
"$P" 39-alert-scroll "0:1400,108,108,108,108,108,108,108,108,108,108:1500" 8     # the last scroll has ended before the picture
printf '0\n' > "$work/mock/flip-alert.snapshot-ui"
"$P" 40-camera "212" 3
# Gallery empties the thumbnail cache that Files and later captures read: in a parallel run every shard runs the
# Gallery captures (FLIP_UI_PREVIEW_EVERY_SHARD), so each has the serial run's cache afterwards.
gallery_fixture() { mkdir -p "$work/cache"; cp -r "$work/thumb-template/99999999999999999999999999999999" "$work/cache/"; }
# Thumbnail rasters are regenerable worker output. Use an executable: sandboxed scenes exec P.
# Every shard restores this scene fixture before the renderer's owner check; Gallery cleanup still runs.
P="$work/thumbnail-preview"
{
    printf '#!/bin/bash\nset -euo pipefail\nfixture_cache=%q\nfixture_template=%q\nrenderer=%q\n' \
        "$work/cache/99999999999999999999999999999999" \
        "$work/thumb-template/99999999999999999999999999999999" "$R/tools/ui-preview.sh"
    cat <<'THUMBNAIL_PREVIEW'
mkdir -p "${fixture_cache%/*}"
cp -r "$fixture_template" "${fixture_cache%/*}/"
export FLIP_UI_PREVIEW_SCRATCH="${FLIP_UI_PREVIEW_SCRATCH:-} $fixture_cache"
exec "$renderer" "$@"
THUMBNAIL_PREVIEW
} > "$P"
chmod 0700 "$P"

gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 41-gallery "28,9,28" 4
gallery_fixture
printf 'image/jpeg\t%s\t\t0\t\t\n' "$work/camera-view.bgra" > "$work/mock/flip-media.prepare"
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 42-gallery-photo "28,9,28:400,28" 5
FLIPUI_CAMERA_FRAME="$work/missing.bgra" "$P" 43-camera-unavailable "212" 3
: > "$work/mock/flip-media.list.gallery"
"$P" 44-gallery-empty "28,9,28" 4
FLIPUI_THEME=dark "$P" 186-gallery-empty-dark "28,9,28" 4
cp "$work/mock/flip-media.gallery-demo" "$work/mock/flip-media.list.gallery"
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 45-gallery-scroll "28,9,28:400,108,108,108" 5
gallery_fixture
cp "$work/mock/flip-media.thumbnails" "$work/preview-thumbnails"
: > "$work/mock/flip-media.thumbnails"
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 46-gallery-unavailable-thumb "28,9,28" 4
cp "$work/preview-thumbnails" "$work/mock/flip-media.thumbnails"
"$P" 47-settings-display "28,7,28,108,108,108,108,108,28" 4
FLIPUI_THEME=dark "$P" 938-settings-display-dark "28,7,28,108,108,108,108,108,28" 4
# the Vortex V3's backlight: a step for each of its eight levels
mkdir -p "$work/backlight"; echo 8 > "$work/backlight/max_brightness"
FLIP_UI_PREVIEW_SCRATCH="$work/backlight" FLIPUI_BACKLIGHT="$work/backlight" "$P" 1122-settings-display-vortex "28,7,28,108,108,108,108,108,28" 4
FLIP_UI_PREVIEW_SCRATCH="$work/backlight" FLIPUI_BACKLIGHT="$work/backlight" FLIPUI_THEME=dark "$P" 1123-settings-display-vortex-dark "28,7,28,108,108,108,108,108,28" 4
"$P" 48-settings-sound "28,7,28,108,108,108,28" 4
FLIPUI_THEME=dark "$P" 896-settings-sound-dark "28,7,28,108,108,108,28" 4
FLIPUI_THEME=dark "$P" 897-settings-notifications-dark "28,7,28,108,108,108,108,28" 3
# Date & time: synthetic switches and zone link (never the host's own zone or settings).
dt="$work/date-time"; mkdir -p "$dt/auto" "$dt/manual" "$dt/etc"; ln -sfn /usr/share/zoneinfo/America/New_York "$dt/etc/localtime"
printf '0\n' > "$dt/manual/auto_time"; printf '0\n' > "$dt/manual/auto_time_zone"
cp -r "$FLIPUI_MOCK" "$dt/mock-fail"; printf '#exit 1\ntime=1 zone=- clock=kept tz=kept rtc=failed\n' > "$dt/mock-fail/flip-nitz.--set-time"
export FLIPUI_TIMEZONE_DIR="$dt/etc" FLIP_SETTINGS_DIR="$dt/auto"
"$P" 49-settings-time "28,7,28,108,108,108,108,108,108,108,28,28" 5
FLIPUI_THEME=dark "$P" 520-date-time-dark "28,7,28,108,108,108,108,108,108,108,28,28" 5
export FLIP_SETTINGS_DIR="$dt/manual"
"$P" 521-date-time-manual "28,7,28,108,108,108,108,108,108,108,28,28,108,108,108,108,108" 6
FLIPUI_THEME=dark "$P" 522-date-time-manual-dark "28,7,28,108,108,108,108,108,108,108,28,28,108,108,108,108,108" 6
"$P" 523-date-time-set-date "28,7,28,108,108,108,108,108,108,108,28,28,108,28" 5
FLIPUI_THEME=dark "$P" 524-date-time-set-date-dark "28,7,28,108,108,108,108,108,108,108,28,28,108,28" 5
"$P" 525-date-time-set-time "28,7,28,108,108,108,108,108,108,108,28,28,108,108,28" 5
FLIPUI_THEME=dark "$P" 526-date-time-set-time-dark "28,7,28,108,108,108,108,108,108,108,28,28,108,108,28" 5
"$P" 527-date-time-zone "28,7,28,108,108,108,108,108,108,108,28,28,108,108,108,108,28" 6
FLIPUI_THEME=dark "$P" 528-date-time-zone-dark "28,7,28,108,108,108,108,108,108,108,28,28,108,108,108,108,28" 6
FLIPUI_MOCK="$dt/mock-fail" "$P" 529-date-time-not-set "28,7,28,108,108,108,108,108,108,108,28,28,108,108,28,28" 5
FLIPUI_THEME=dark FLIPUI_MOCK="$dt/mock-fail" "$P" 530-date-time-not-set-dark "28,7,28,108,108,108,108,108,108,108,28,28,108,108,28,28" 5
unset FLIPUI_TIMEZONE_DIR FLIP_SETTINGS_DIR
"$P" 50-settings-devices "28,7,28,108,28" 4
FLIPUI_THEME=dark "$P" 939-settings-devices-dark "28,7,28,108,28" 4
devices_visible() {        # Bluetooth on, the phone visible for its two minutes
 mock_value flip-settings-info "$(sed 's/^bluetooth_enabled.*/bluetooth_enabled\t1\nbluetooth_visible\t1/' "$FLIPUI_MOCK/flip-settings-info")
"
 "$P" 1066-settings-devices-visible "28,7,28,108,28,108,108,108" 4
 FLIPUI_THEME=dark "$P" 1067-settings-devices-visible-dark "28,7,28,108,28,108,108,108" 4
}
isolated_mock devices_visible
sharing_page() {           # Settings > Network > Hotspot & tethering, on a phone whose cable and Bluetooth share too
 sharing="28,7,28,28,108,108,108,108,28"
 facts() { mock_value flip-settings-info "$(grep -v -e '^usb_' -e '^bluetooth_' "$FLIPUI_MOCK/flip-settings-info")
usb_file_transfer	$1
usb_networking	$2
usb_tethering	$3
bluetooth_enabled	1
bluetooth_tethering	$4
"; }
 mock_value flip-usb ""; mock_value flip-bt-tether ""
 facts off off off 0; "$P" 1090-settings-sharing "$sharing" 4; FLIPUI_THEME=dark "$P" 1091-settings-sharing-dark "$sharing" 4
 facts on on on 1; "$P" 1092-settings-sharing-on "$sharing" 4; FLIPUI_THEME=dark "$P" 1093-settings-sharing-on-dark "$sharing" 4
 # the cable's files stopped: said on Bluetooth & USB, its last row
 facts failed off off 0; usb="28,7,28,108,28,108,108,108,108"
 "$P" 1094-settings-usb-failed "$usb" 4; FLIPUI_THEME=dark "$P" 1095-settings-usb-failed-dark "$usb" 4
}
isolated_mock sharing_page
"$P" 51-settings-power "28,7,28,108,108,108,108,108,108,108,28,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 940-settings-power-dark "28,7,28,108,108,108,108,108,108,108,28,108,108,108,108,108,28" 5
power_menu="116=1:2200,116=0:300"
"$P" 192-confirm-reboot "$power_menu,108,28" 5                 # Power: Screen off, Restart, Power off
"$P" 193-confirm-power-off "$power_menu,108,108,28" 5
FLIPUI_THEME=dark "$P" 194-confirm-reboot-dark "$power_menu,108,28" 5
FLIPUI_THEME=dark "$P" 195-confirm-power-off-dark "$power_menu,108,108,28" 5
"$P" 52-message-details "30:400,28:400,139:400,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 223-message-details-dark "30:400,28:400,139:400,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 53-devices-dark "28,7,28,108,28" 4
: > "$work/mock/flip-media.thumbnails"
"$P" 221-conversation-photo-placeholder "30:400,28" 3
FLIPUI_THEME=dark "$P" 222-conversation-photo-placeholder-dark "30:400,28" 3
cp "$work/preview-thumbnails" "$work/mock/flip-media.thumbnails"
"$P" 55-display-dropdown "28,7,28,108,108,108,108,108,28,108" 4

(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 56-call-active "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 941-call-active-dark "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 57-call-muted "0:2000,139,28" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 942-call-muted-dark "0:2000,139,28" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 58-call-speaker "0:2000,28" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 943-call-speaker-dark "0:2000,28" 4
wait "$producer"; : > "$work/events"
# Wired headset: the stock status-bar icons (with / without a microphone; switch 4100 = SW_MICROPHONE_INSERT,
# 4098 = SW_HEADPHONE_INSERT), and a headset call put on the loudspeaker: its softkey goes back to the headset.
"$P" 750-home-headset "4100=1:300" 3
FLIPUI_THEME=dark "$P" 751-home-headset-dark "4100=1:300" 3
"$P" 752-home-headphones "4098=1:300" 3
FLIPUI_THEME=dark "$P" 753-home-headphones-dark "4098=1:300" 3
for theme in light dark; do
    capture=754-call-headset-speaker
    [ "$theme" = light ] || capture=755-call-headset-speaker-dark
    (sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
    FLIPUI_THEME="$theme" "$P" "$capture" "4100=1:200,0:2000,28" 4
    wait "$producer"; : > "$work/events"
done
(sleep 2; printf '%s +FLIPCALL: 2,0,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 59-call-dialing "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 2,0,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 944-call-dialing-dark "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events"; sleep 1; printf '%s +FLIPCALL: idle\n' "$(date +%s)" >> "$work/events") & producer=$!
"$P" 60-call-ended "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events"; sleep 1; printf '%s +FLIPCALL: idle\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIPUI_THEME=dark "$P" 945-call-ended-dark "" 4
wait "$producer"; : > "$work/events"
# One call's Options (Mute, Hold call / Resume call), the held call, and a hold the radio refused (toast). The
# identity record names the call as the adapter does, so Hold is offered; flip-call is the preview's mock.
call_line() { printf '%s +FLIPCALLID: 1,0123456789abcdef.1\n%s +FLIPCALL: %s,1,1,"+15550100100"\n' "$(date +%s)" "$(date +%s)" "$1" >> "$work/events"; }
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    (sleep 2; call_line 0) & producer=$!
    FLIPUI_THEME="$theme" "$P" "$((880 + dark))-incall-options$suffix" "0:2600,139" 4
    wait "$producer"; : > "$work/events"
    (sleep 2; call_line 1) & producer=$!
    FLIPUI_THEME="$theme" "$P" "$((882 + dark))-incall-on-hold$suffix" "" 4
    wait "$producer"; : > "$work/events"
    (sleep 2; call_line 1) & producer=$!
    FLIPUI_THEME="$theme" "$P" "$((884 + dark))-incall-held-options$suffix" "0:2600,139" 4
    wait "$producer"; : > "$work/events"
    printf '#exit 1\nCall request failed\n' > "$work/mock/flip-call"
    (sleep 2; call_line 0) & producer=$!
    FLIPUI_THEME="$theme" "$P" "$((886 + dark))-incall-hold-failed$suffix" "0:2600,139,108,28" 5
    wait "$producer"; : > "$work/events"; rm -f "$work/mock/flip-call"
done
# Two calls: the adapter's snapshot (FLIPUI_CALLS) and its records, each call named. A waiting call over
# a connected one; a call with another on hold; their Options (Swap call); a call added beside one (Add call, dialled
# while the first is held).
calls_now() {    # INDEX:STATE ...: the snapshot first, then every call's records, as flip-rild publishes them
    { echo $$; for c in "$@"; do printf '+FLIPCALL: %s,1,%s,"+1555010010%s"\n' "${c#*:}" "${c%%:*}" "${c%%:*}"; done; } > "$work/calls"
    for c in "$@"; do
        printf '%s +FLIPCALLID: %s,0123456789abcdef.%s\n%s +FLIPCALL: %s,1,%s,"+1555010010%s"\n' "$(date +%s)" \
            "${c%%:*}" "${c%%:*}" "$(date +%s)" "${c#*:}" "${c%%:*}" "${c%%:*}" >> "$work/events"
    done
}
printf '{"candidate":false,"category":0,"routing":0,"radio_count":1,"property_count":0}\nOK\n' > "$work/mock/flip-modemd"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    (sleep 2; calls_now 1:0; sleep 0.6; calls_now 1:0 2:5) & producer=$!
    FLIPUI_CALLS="$work/calls" FLIPUI_THEME="$theme" "$P" "$((460 + dark))-two-calls-waiting$suffix" "" 4
    wait "$producer"; : > "$work/events"
    (sleep 2; calls_now 1:0 2:1) & producer=$!
    FLIPUI_CALLS="$work/calls" FLIPUI_THEME="$theme" "$P" "$((462 + dark))-two-calls-held$suffix" "" 4
    wait "$producer"; : > "$work/events"
    (sleep 2; calls_now 1:0 2:1) & producer=$!
    FLIPUI_CALLS="$work/calls" FLIPUI_THEME="$theme" "$P" "$((464 + dark))-two-calls-options$suffix" "0:2600,139" 4
    wait "$producer"; : > "$work/events"
    (sleep 2; calls_now 1:0) & producer=$!
    FLIPUI_CALLS="$work/calls" FLIPUI_THEME="$theme" "$P" "$((466 + dark))-two-calls-adding$suffix" \
        "0:2600,139:500,108:300,108:300,28:800,3:150,4:150,5:150,6:150,7:150,8:150,9:150,10:150,11:150,3:400,231" 9
    wait "$producer"; : > "$work/events"
done
rm -f "$work/mock/flip-modemd" "$work/calls"
# A call to the SIM's voicemail number goes by "Voicemail", the name alone (stock CallerInfo markAsVoiceMail).
printf '+15550100199\n' > "$work/mock/flip-voicemail-number"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    (sleep 2; printf '%s +FLIPCALL: 0,0,1,"+15550100199"\n' "$(date +%s)" >> "$work/events") & producer=$!
    FLIPUI_THEME="$theme" "$P" "$((468 + dark))-call-voicemail$suffix" "" 4
    wait "$producer"; : > "$work/events"
done
rm -f "$work/mock/flip-voicemail-number"
# Emergency callback mode (stock TeleService): the notice when it begins, the ongoing row in Notifications with the
# time left, and Open's question. The radio adapter's published state is the fixture (ecbm, ecbm-ends).
mkdir -p "$work/ecbm-device"; printf '1\n' > "$work/ecbm-device/ecbm"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    printf '%s\n' "$(( $(date +%s) + 287 ))" > "$work/ecbm-device/ecbm-ends"
    rm -f "$work/ecbm-device/ecbm"                                    # it begins while the screen is up
    (sleep 2; printf '1\n' > "$work/ecbm-device/ecbm"; printf '%s +FLIPECBM: entered\n' "$(date +%s)" >> "$work/events") & producer=$!
    # the time left is counted from ecbm-ends: in a parallel run one shard renders the three, as the serial run does
    FLIP_UI_PREVIEW_GROUP=callback-mode FLIP_UI_PREVIEW_SCRATCH="$work/ecbm-device/ecbm" FLIP_DEVICE_DIR="$work/ecbm-device" \
        FLIPUI_THEME="$theme" "$P" "$((470 + dark))-callback-mode-notice$suffix" "" 4
    wait "$producer"; : > "$work/events"
    FLIP_UI_PREVIEW_GROUP=callback-mode FLIP_DEVICE_DIR="$work/ecbm-device" FLIPUI_THEME="$theme" "$P" "$((472 + dark))-callback-mode-row$suffix" "158:1200,139:1500" 4
    FLIP_UI_PREVIEW_GROUP=callback-mode FLIP_DEVICE_DIR="$work/ecbm-device" FLIPUI_THEME="$theme" "$P" "$((474 + dark))-callback-mode-exit$suffix" "158:1200,139:1500,28:1200" 5
done
# The SMS one (OP12, after a text to 911): its row and its question.
rm -f "$work/ecbm-device/ecbm" "$work/ecbm-device/ecbm-ends"; printf '1\n' > "$work/ecbm-device/scbm"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    printf '%s\n' "$(( $(date +%s) + 241 ))" > "$work/ecbm-device/scbm-ends"
    FLIP_DEVICE_DIR="$work/ecbm-device" FLIPUI_THEME="$theme" "$P" "$((476 + dark))-sms-callback-mode-exit$suffix" "158:1200,139:1500,28:1200" 5
done
rm -rf "$work/ecbm-device"
# *#06# as typed: isolate its fictional override; later About Status retains the original mock bytes.
preview_device_id() {
 mock_value flip-device-identity.status $'imei\t351234567890123\niccid\t\nims\tRegistered\n'
 "$P" 478-device-id "0:1500,522:250,523:250,11:250,7:250,523:1500" 5
 FLIPUI_THEME=dark "$P" 479-device-id-dark "0:1500,522:250,523:250,11:250,7:250,523:1500" 5
}
isolated_mock preview_device_id
# First boot (docs/ui/first-boot.md): the pages while setup is pending; the radio has a SIM here, so the SIM page is
# skipped; no network time yet, so the Date & time page is shown.
mkdir -p "$work/setup-settings"; printf '1\n' > "$work/setup-settings/setup_pending"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    FLIP_SETTINGS_DIR="$work/setup-settings" FLIP_SETUP_NITZ="$work/no-nitz" FLIPUI_THEME="$theme" "$P" "$((1130 + dark))-first-boot-minimal$suffix" "" 3
    FLIP_SETTINGS_DIR="$work/setup-settings" FLIP_SETUP_NITZ="$work/no-nitz" FLIPUI_THEME="$theme" "$P" "$((480 + dark))-first-boot-wifi$suffix" "0:1500,139:800" 4
    FLIP_SETTINGS_DIR="$work/setup-settings" FLIP_SETUP_NITZ="$work/no-nitz" FLIPUI_THEME="$theme" "$P" "$((482 + dark))-first-boot-time$suffix" "0:1500,139:800,139:800" 4
    FLIP_SETTINGS_DIR="$work/setup-settings" FLIP_SETUP_NITZ="$work/no-nitz" FLIPUI_THEME="$theme" "$P" "$((484 + dark))-first-boot-done$suffix" "0:1500,139:800,139:800,139:800" 5
done
rm -rf "$work/setup-settings"
# Minimal mode (docs/ui/minimal-mode.md): the question of its switch, then what is left: the Menu (its second page: no
# Radio), Settings > System, Network without the hotspot, USB with file transfer only
preview_minimal() {
 mkdir -p "$work/minimal-settings" "$work/no-settings"; printf '1\n' > "$work/minimal-settings/minimal_mode"
 : > "$FLIPUI_MOCK/flip-usb"
 : > "$FLIPUI_MOCK/flip-ffmpeg-live"
 mock_value flip-settings-info "$(cat "$work/mock/flip-settings-info")"$'\nusb_file_transfer\toff\nusb_networking\toff\nusb_tethering\toff\n'
 local theme dark suffix
 for theme in light dark; do
  dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
  export FLIPUI_THEME="$theme"
  FLIP_SETTINGS_DIR="$work/no-settings" "$P" "$((1132 + dark))-minimal-question$suffix" "28,7,28,108,108,108,108,108,108,108,28,108,108,108,108,28" 6
  export FLIP_SETTINGS_DIR="$work/minimal-settings"
  "$P" "$((1134 + dark))-minimal-system$suffix" "28,6,28,108,108,108,108,108,108,108,28,108,108,108,108" 6
  "$P" "$((1136 + dark))-minimal-menu$suffix" "28:600" 3
  "$P" "$((1138 + dark))-minimal-menu-2$suffix" "28:600,105:600" 3
  "$P" "$((1140 + dark))-minimal-network$suffix" "28,6,28,28" 4
  "$P" "$((1142 + dark))-minimal-usb$suffix" "28,6,28,108,28,108,108,108,108" 5
  unset FLIP_SETTINGS_DIR
 done
 rm -rf "$work/minimal-settings" "$work/no-settings"
}
( isolated_mock preview_minimal )
# Browser (docs/ui/browser.md): the start page with bookmarks, a page (tests/web_stub.py draws it in Firefox's place),
# its Options, a password typed for it, a page still loading, the browser starting, one that ended by itself, the
# extensions with one's Options, and the question about what a new one may do; a page that asks to notify and does,
# what a page plays in Now playing, the Mozilla account with a page for another device, and
# what End offers; the pop-up while it starts and ends
preview_web() {
 : > "$FLIPUI_MOCK/flip-browser"
 printf 'https://news.example/harbour\tHarbour News\t\nhttps://tides.example/\tTide tables\t\n' > "$FLIPUI_MOCK/bookmarks"
 export FLIPUI_WEB="$R/tests/web_stub.py"
 local theme dark suffix home="28:900,105:400,6:300,28:1200" page="28:900,105:400,6:300,28:1200,108,28:2000"
 for theme in light dark; do
  dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
  export FLIPUI_THEME="$theme"
  "$P" "$((1158 + dark))-menu-browser$suffix" "28:900,105:400,6" 3
  "$P" "$((1160 + dark))-browser-start$suffix" "$home" 5
  "$P" "$((1162 + dark))-browser-page$suffix" "$page" 7
  "$P" "$((1164 + dark))-browser-options$suffix" "$page,139" 8
  FLIP_WEB_STUB=secret "$P" "$((1166 + dark))-browser-password$suffix" "$page,103,103,103,103,103,103,103,28" 9
  FLIP_WEB_STUB=loading "$P" "$((1168 + dark))-browser-loading$suffix" "$page" 7
  FLIP_WEB_STUB=slow "$P" "$((1170 + dark))-browser-starting$suffix" "$page" 7
  FLIP_WEB_STUB=gone "$P" "$((1172 + dark))-browser-stopped$suffix" "$page" 7
  "$P" "$((1174 + dark))-browser-extensions$suffix" "$home,108,108,108,28:2500" 7
  "$P" "$((1176 + dark))-browser-extension-options$suffix" "$home,108,108,108,28:2500,108,139" 8
  FLIP_WEB_STUB=ask "$P" "$((1178 + dark))-browser-extension-asks$suffix" "$page" 7
  FLIP_WEB_STUB=notify "$P" "$((1180 + dark))-browser-notifications-ask$suffix" "$page" 7
  FLIP_WEB_STUB=notify "$P" "$((1182 + dark))-browser-notice$suffix" "$page,139" 8
  FLIP_WEB_STUB=notify "$P" "$((1184 + dark))-browser-notifications$suffix" "$page,139:9500,116:700,116:900,139" 20
  FLIP_WEB_STUB=sound "$P" "$((1186 + dark))-browser-now-playing$suffix" "$page,116:700,116:900,28:900,105:500,108,103,105:300,28:900,28" 13
  "$P" "$((1188 + dark))-browser-account$suffix" "$home,108,108,108,108,28:2500" 7
  FLIP_WEB_STUB=signed "$P" "$((1190 + dark))-browser-account-signed-in$suffix" "$home,108,108,108,108,28:2500" 7
  FLIP_WEB_STUB=slow "$P" "$((1196 + dark))-browser-extensions-starting$suffix" "$home,108,108,108,28:2500" 7
  FLIP_WEB_STUB=slowend "$P" "$((1198 + dark))-browser-closing$suffix" "$page,116,108,28:1200" 9
  "$P" "$((1194 + dark))-browser-end-key$suffix" "$page,116" 8
  FLIP_WEB_STUB=signed "$P" "$((1192 + dark))-browser-send-to-device$suffix" "$page,139,108,108,108,108,108,108,108,108,108,108,28" 11
 done
}
( isolated_mock preview_web )
# Links (docs/ui/links.md): a message's, one chosen, what is offered for it; a part of a message chosen; a received file
# that is a web page, in the browser, and its Options; one that was only a link.
preview_links() {
 local id=11111111111111111111111111111111 other=22222222222222222222222222222222 store="$work/link-files" theme dark suffix
 local text='The walk is on https://trails.example/harbour/spring-loop?from=pier and the menu at tides.example/menu, see you!'
 local chat="30:400,28:1500" select="30:400,28:1500,139:1200,108,108,108,108,28:500" files="28:900,6:300,28:1200,28:1200"
 : > "$FLIPUI_MOCK/flip-browser"; : > "$FLIPUI_MOCK/flip-ffmpeg-live"
 printf '%s\toutgoing\tDelivered\t10:20 AM\t+15550100100\tSee you at the park.\n%s\tincoming\tRead\t10:24 AM\t+15550100100\t%s\n' "$other" "$id" "$text" > "$FLIPUI_MOCK/flip-message.thread-ui"
 printf '%s\tincoming\tRead\tNov 16, 10:24 AM\t+15550100100\t%s\n%s\tmeta\tsms\t0\t0\t\n' "$id" "$text" "$id" > "$FLIPUI_MOCK/flip-message.show-ui"
 mkdir -p "$store/page" "$store/link"
 printf '<html><body><p>%0300d</p></body></html>' 0 > "$store/page/Leaflet.html"
 printf '<html><body><a href="https://trails.example/harbour">https://trails.example/harbour</a></body></html>' > "$store/link/bluetooth_content_share.html"
 export FLIPUI_WEB="$R/tests/web_stub.py" FLIP_FILE_MOUNTS="$work/no-mounts"
 for theme in light dark; do
  dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
  export FLIPUI_THEME="$theme"
  "$P" "$((1298 + dark))-conversation-links$suffix" "$chat" 4
  "$P" "$((1300 + dark))-conversation-link-chosen$suffix" "$chat,108:200,108:300" 4
  "$P" "$((1302 + dark))-link-options$suffix" "$chat,108:200,28:500" 5
  "$P" "$((1304 + dark))-message-options-select$suffix" "$chat,139:1200" 5
  "$P" "$((1306 + dark))-select-text$suffix" "$select" 6
  "$P" "$((1308 + dark))-select-text-begun$suffix" "$select,108,106,28,106,106:300" 7
  FLIP_FILE_ROOT="$store/page" "$P" "$((1310 + dark))-file-page-options$suffix" "$files,28:2500,139:600" 10
  FLIP_FILE_ROOT="$store/link" "$P" "$((1312 + dark))-file-link-options$suffix" "$files,28:900" 7
 done
}
( isolated_mock preview_links )
# The camera on the outer display (docs/ui/outer-display.md): the view, a photo taken, no camera.
preview_outer_camera() {
 "$P" 1314-outer-camera "252=1:600,212:800" 4
 "$P" 1315-outer-camera-saved "0:1500,252=1:600,212:600,183:500" 4
 FLIPUI_CAMERA_FRAME="$work/missing.bgra" "$P" 1316-outer-camera-unavailable "252=1:600,212:800" 4
}
( isolated_mock preview_outer_camera )
# Voicemail (visual_voicemail.c): off, asking the carrier, the list (played, its Options, Delete), no connection, no
# voicemails, a carrier without it; its row in Notifications; the Messages key's menu and the count at Home's bell. What vvmd keeps for the interface is written here.
preview_voicemail() {
 local kept="$work/vvm" keys="28:900,105:400,6:300,28:1200" theme dark suffix
 mkdir -p "$kept"; export FLIP_VVM_DIR="$kept"
 mock_value flip-vvm "$(printf 'on\nx')"
 mailbox() {
  printf '%s\n' "$1" > "$kept/state"; : > "$kept/list"
  [ -n "${2:-}" ] || printf '%s\t%s\t%s\t%s\t%s\t/sound/%s.amr\n' a1 1797944400 0 23 +15550100101 1 a2 1797858000 0 71 +15550100177 2 \
   a3 1797771600 1 8 '' 3 a4 1797598800 1 134 +15550100102 4 > "$kept/list"
 }
 for theme in light dark; do
  dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
  export FLIPUI_THEME="$theme"
  rm -f "$kept/state" "$kept/list"; mock_value flip-vvm "$(printf 'off\nx')"
  "$P" "$((1212 + dark))-voicemail-off$suffix" "$keys" 4
  "$P" "$((1214 + dark))-voicemail-turn-on$suffix" "$keys,28:900" 5
  mock_value flip-vvm "$(printf 'unsupported\nx')"; "$P" "$((1216 + dark))-voicemail-not-offered$suffix" "$keys" 4
  mock_value flip-vvm "$(printf 'on\nx')"
  mailbox waiting none; "$P" "$((1218 + dark))-voicemail-waiting-for-carrier$suffix" "$keys" 4
  mailbox ready none; "$P" "$((1220 + dark))-voicemail-none$suffix" "$keys" 4
  mailbox ready; "$P" "$((1222 + dark))-voicemail-list$suffix" "$keys" 4
  "$P" "$((1224 + dark))-voicemail-options$suffix" "$keys,108:300,139:900" 5
  "$P" "$((1226 + dark))-voicemail-delete$suffix" "$keys,139:500,108,108,28:900" 6
  "$P" "$((1228 + dark))-voicemail-turn-off$suffix" "$keys,139:500,108,108,108,108,108,28:900" 6
  "$P" "$((1230 + dark))-voicemail-in-notifications$suffix" "139:1500" 4
  "$P" "$((1252 + dark))-messages-key$suffix" "155:1200" 3
  "$P" "$((1254 + dark))-home-notifications-count$suffix" "" 3
  mailbox "offline new"; "$P" "$((1232 + dark))-voicemail-no-connection$suffix" "$keys" 4
 done
}
( isolated_mock preview_voicemail )
# Voicemail waiting (stock NotificationMgr.updateMwi): two messages; the status-bar icon and the Notifications row
# ("New voicemail (2)", "Dial <the voicemail number>"). A lasting low-battery row (the warning stands until charging).
# The Recorder (stock TctSoundRecorder): its page and its Recordings in Files.
printf '2\n' > "$work/voicemail-waiting"; printf '+15550100199\n' > "$work/mock/flip-voicemail-number"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    FLIP_VOICEMAIL_STATE="$work/voicemail-waiting" FLIPUI_THEME="$theme" "$P" "$((486 + dark))-voicemail-notification$suffix" "139:1500" 4
    FLIPUI_BATTERY="0:50:Discharging,2500:15:Discharging" FLIPUI_THEME="$theme" "$P" "$((488 + dark))-low-battery-row$suffix" "0:3500,158:800,139:1500" 7
    # its own phone storage: Recordings is made when it is opened, and must not appear in the later Files captures
    mkdir -p "$work/recorder-files/Recordings"
    : > "$work/recorder-files/Recordings/Voice note 2026-11-20 09.15.02.m4a"
    FLIP_FILE_ROOT="$work/recorder-files" FLIPUI_THEME="$theme" "$P" "$((490 + dark))-recorder$suffix" "28:900,105:400,5:300,28:1200" 4
    FLIP_FILE_ROOT="$work/recorder-files" FLIPUI_THEME="$theme" "$P" "$((492 + dark))-recorder-recordings$suffix" "28:900,105:400,5:300,28:1200,139:1200" 5
done
rm -f "$work/voicemail-waiting" "$work/mock/flip-voicemail-number"; rm -rf "$work/recorder-files"
# Settings > Calls and its pages (build/gui/call_settings.c): the list, Answer options, Call forwarding read from the network
# (synthetic answers: all and unanswered calls forwarded to a test number, whole on its second line), one reason's number page, Call waiting; and the
# network refusing (stock's error in place of the rows).
cs="28:900,7:300,28:1200,108:120,108:120,28:1200"
cp "$work/mock/flip-modemd" "$work/mock/modemd.saved" 2>/dev/null || true
printf '+FLIPSS: cf,0,1,1,0,+15550100123\n+FLIPSS: cf,1,0,1,0,\n+FLIPSS: cf,2,1,1,20,+15550100123\n+FLIPSS: cf,3,0,1,0,\n+FLIPSS: cw,1\nOK\n' > "$work/mock/flip-modemd"
for theme in light dark; do
    dark=0 suffix=; [ "$theme" = light ] || { dark=1 suffix=-dark; }
    FLIPUI_THEME="$theme" "$P" "$((494 + dark))-call-settings$suffix" "$cs" 5
    # Blocked calls (call_filter.c): anyone, anyone except, the numbers, one unblocked, one typed
    mkdir -p "$work/filter"; rm -f "$work"/filter/call_filter* "$work/filter/blocked_numbers"
    blocked="$cs,108:200,108:200,28:900"
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1280 + dark))-blocked-calls$suffix" "$blocked" 7
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1284 + dark))-blocked-numbers-none$suffix" "$blocked,108:300,28:900" 8
    printf '1\n' > "$work/filter/call_filter"; printf '1\n' > "$work/filter/call_filter_restricted"
    printf '+15550100102\n+15550100177\n' > "$work/filter/blocked_numbers"
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1282 + dark))-blocked-calls-except$suffix" "$blocked" 7
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1286 + dark))-blocked-numbers$suffix" "$blocked,108:300,108:300,108:300,28:900" 9
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1288 + dark))-blocked-number-unblock$suffix" "$blocked,108:300,108:300,108:300,28:900,28:900" 10
    FLIP_SETTINGS_DIR="$work/filter" FLIPUI_THEME="$theme" "$P" "$((1290 + dark))-blocked-number-add$suffix" "$blocked,108:300,108:300,108:300,28:900,139:900" 10
    FLIPUI_THEME="$theme" "$P" "$((496 + dark))-answer-options$suffix" "$cs,28:1200" 7
    FLIPUI_THEME="$theme" "$P" "$((498 + dark))-call-forwarding$suffix" "$cs,108:120,108:120,108:200,28:2500" 9
    FLIPUI_THEME="$theme" "$P" "$((500 + dark))-call-forwarding-number$suffix" "$cs,108:120,108:120,108:200,28:2500,108:150,108:150,28:1200" 11
    FLIPUI_THEME="$theme" "$P" "$((502 + dark))-call-waiting$suffix" "$cs,108:120,108:120,108:120,108:200,28:2500" 9
done
# The network refuses (this line: RIL 38): the whole error in place of rows whose state is unknown, nothing to change.
printf 'ERROR ss 38\n' > "$work/mock/flip-modemd"
"$P" 504-call-forwarding-error "$cs,108:120,108:120,108:200,28:2500" 9
FLIPUI_THEME=dark "$P" 505-call-forwarding-error-dark "$cs,108:120,108:120,108:200,28:2500" 9
"$P" 506-call-waiting-error "$cs,108:120,108:120,108:120,108:200,28:2500" 9
FLIPUI_THEME=dark "$P" 507-call-waiting-error-dark "$cs,108:120,108:120,108:120,108:200,28:2500" 9
# Still reading (the network has not answered): "Reading settings…", no switch, no Change.
printf '#hang\n' > "$work/mock/flip-modemd"
"$P" 508-call-forwarding-reading "$cs,108:120,108:120,108:200,28:2500" 9
FLIPUI_THEME=dark "$P" 509-call-forwarding-reading-dark "$cs,108:120,108:120,108:200,28:2500" 9
"$P" 510-call-waiting-reading "$cs,108:120,108:120,108:120,108:200,28:2500" 9
FLIPUI_THEME=dark "$P" 511-call-waiting-reading-dark "$cs,108:120,108:120,108:120,108:200,28:2500" 9
if [ -e "$work/mock/modemd.saved" ]; then mv "$work/mock/modemd.saved" "$work/mock/flip-modemd"; else rm -f "$work/mock/flip-modemd"; fi
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"composer-after-call"* ]]; then
    for theme in light dark; do
        capture=228-composer-after-call
        [ "$theme" = light ] || capture=229-composer-after-call-dark
        (sleep 3.2; printf '%s +FLIPCALL: 0,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events"
         sleep 2.75; printf '%s +FLIPCALL: idle\n' "$(date +%s)" >> "$work/events") & producer=$!
        FLIPUI_THEME="$theme" "$P" "$capture" "30:400,139:400,28:450,108:2950,116" 10
        wait "$producer"; : > "$work/events"
    done
fi
"$P" 61-wifi-options "28,7,28,28,108,108,28:400,139" 5
"$P" 62-contacts-options "138,139" 3
"$P" 63-contact-options "138,28,139" 3
FLIPUI_THEME=dark "$P" 744-contact-options-dark "138,28,139" 3
cp "$work/contacts" "$work/contacts-routed"; printf 'R 2\t0\t1\n' >> "$work/contacts-routed"   # Morgan Chen routed
FLIP_CONTACTS="$work/contacts-routed" "$P" 792-contact-options-routed "138,108,108,108,108,108,28:900,139" 4
FLIP_CONTACTS="$work/contacts-routed" FLIPUI_THEME=dark "$P" 793-contact-options-routed-dark "138,108,108,108,108,108,28:900,139" 4
# A contact's photo: Gallery "Set as contact photo" asks for the contact; Alex Rivera (contact 1) with a photo
# made as flip-media makes it (96 px, centre-cropped, BGRA) from the fixture camera picture
"$P" 794-contact-photo-choose "28,9,28:1200,139:800,108,108,108:300,28:1200" 6
FLIPUI_THEME=dark "$P" 795-contact-photo-choose-dark "28,9,28:1200,139:800,108,108,108:300,28:1200" 6
mkdir -p "$work/contact-photos"
python3 -I -c 'import sys; from PIL import Image, ImageOps; im=ImageOps.fit(Image.open(sys.argv[1]).convert("RGBA"),(96,96)); open(sys.argv[2],"wb").write(im.tobytes("raw","BGRA"))' \
  "$work/Photo_20261116_152400Z_000000001.jpg" "$work/contact-photos/1.bgra"
FLIP_CONTACT_PHOTOS="$work/contact-photos" "$P" 796-contact-with-photo "138,28" 3
FLIP_CONTACT_PHOTOS="$work/contact-photos" FLIPUI_THEME=dark "$P" 797-contact-with-photo-dark "138,28" 3
FLIP_CONTACT_PHOTOS="$work/contact-photos" "$P" 810-contact-options-photo "138,28,139,108,108,108,108,108" 4   # Remove photo
FLIP_CONTACT_PHOTOS="$work/contact-photos" "$P" 811-contacts-list-photo "138" 3
FLIP_CONTACT_PHOTOS="$work/contact-photos" FLIPUI_THEME=dark "$P" 812-contacts-list-photo-dark "138" 3
# Calculator (docs/ui/calculator.md): empty; 1,234,567 x 8 with its result; 1 / 0 = Error
calc="28:900,105:400,3,28:900"                 # Menu, its second page, the second place
"$P" 813-calculator "$calc" 4
FLIPUI_THEME=dark "$P" 814-calculator-dark "$calc" 4
"$P" 815-calculator-result "$calc,2,3,4,5,6,7,8,106,9,28:600" 6
FLIPUI_THEME=dark "$P" 816-calculator-result-dark "$calc,2,3,4,5,6,7,8,106,9,28:600" 6
"$P" 817-calculator-error "$calc,2,105,11,28:600" 5
FLIPUI_THEME=dark "$P" 818-calculator-error-dark "$calc,2,105,11,28:600" 5
# Full negative ten-digit operands, including the operator and grouped digits, stay on one line.
calc_nines="10:120,10:120,10:120,10:120,10:120,10:120,10:120,10:120,10:120,10:120"
"$P" 1006-calculator-longest-input "$calc,$calc_nines,523:150,106:150,$calc_nines,523:150,28:600" 9
FLIPUI_THEME=dark "$P" 1007-calculator-longest-input-dark "$calc,$calc_nines,523:150,106:150,$calc_nines,523:150,28:600" 9
# Note (docs/ui/note.md): empty, then three synthetic notes (their dates fixed), a note, the editor, Options, Details,
# the delete question. Its own media root, so no other capture sees the notes.
note="28:900,105:400,4,28:900"                 # Menu, its second page, the third place
mkdir -p "$work/note-empty" "$work/note-media/Note"
FLIP_MEDIA_ROOT="$work/note-empty" "$P" 820-note-empty "$note" 4
FLIP_MEDIA_ROOT="$work/note-empty" FLIPUI_THEME=dark "$P" 821-note-empty-dark "$note" 4
printf 'Buy milk, eggs and bread' > "$work/note-media/Note/1795100000000.txt"
printf 'Call the dentist on Monday about the appointment\nAsk about the cleaning' > "$work/note-media/Note/1795000000000.txt"
printf 'Gate code 4512' > "$work/note-media/Note/1794900000000.txt"
touch -d '2026-11-20 09:15' "$work/note-media/Note/1795100000000.txt"; touch -d '2026-11-18 17:40' "$work/note-media/Note/1795000000000.txt"
touch -d '2026-11-16 08:05' "$work/note-media/Note/1794900000000.txt"
FLIP_MEDIA_ROOT="$work/note-media" "$P" 822-note-list "$note" 4
FLIP_MEDIA_ROOT="$work/note-media" FLIPUI_THEME=dark "$P" 823-note-list-dark "$note" 4
FLIP_MEDIA_ROOT="$work/note-media" "$P" 824-note-view "$note,108,28:900" 5
FLIP_MEDIA_ROOT="$work/note-media" FLIPUI_THEME=dark "$P" 825-note-view-dark "$note,108,28:900" 5
FLIP_MEDIA_ROOT="$work/note-media" "$P" 826-note-edit "$note,108,28:900,28:900" 6
FLIP_MEDIA_ROOT="$work/note-media" FLIPUI_THEME=dark "$P" 955-note-edit-dark "$note,108,28:900,28:900" 6
FLIP_MEDIA_ROOT="$work/note-media" "$P" 827-note-options "$note,139" 5
FLIP_MEDIA_ROOT="$work/note-media" "$P" 828-note-details "$note,139:800,108,108,108,28:900" 6
FLIP_MEDIA_ROOT="$work/note-media" "$P" 829-note-delete "$note,139:800,108,108,108,108,108,28:900" 6
select="$note,139:800,108,108,108,108:300,28:900,28,108,108"   # Options, Select; the first selected
FLIP_MEDIA_ROOT="$work/note-media" "$P" 830-note-select "$select" 8
FLIP_MEDIA_ROOT="$work/note-media" FLIPUI_THEME=dark "$P" 831-note-select-dark "$select" 8
FLIP_MEDIA_ROOT="$work/note-media" "$P" 832-note-select-options "$select,139" 9
(sleep 2; printf '%s +FLIPCALL: 4,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIP_CONTACT_PHOTOS="$work/contact-photos" "$P" 798-incoming-call-photo "" 4
wait "$producer"; : > "$work/events"
(sleep 2; printf '%s +FLIPCALL: 4,1,1,"+15550100100"\n' "$(date +%s)" >> "$work/events") & producer=$!
FLIP_CONTACT_PHOTOS="$work/contact-photos" FLIPUI_THEME=dark "$P" 799-incoming-call-photo-dark "" 4
wait "$producer"; : > "$work/events"
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 752-contact-share "138,28,139,108,28:900,48:600" 4    # Share: the card attached to a new message (fixture draft kept)
"$P" 776-contact-ringtone "138,28,139,108,108,108,28:600" 4   # Set ringtone (stock menu_set_ring_tone): Default, the tones, None
# The phone lock (docs/ui/screen-lock.md): its own credential and stand-in answers, so no other capture locks.
mkdir -p "$work/lock"; echo '{}' > "$work/lock/credential"; echo pin > "$work/mock/flip-lock.status"
printf '#exit 1\nwait 30\n' > "$work/mock/flip-lock.check"
FLIP_LOCK_DIR="$work/lock" "$P" 778-lock-screen "3,4,5" 3
FLIP_LOCK_DIR="$work/lock" FLIPUI_THEME=dark "$P" 779-lock-screen-dark "3,4,5" 3
FLIP_LOCK_DIR="$work/lock" "$P" 780-lock-screen-wait "3,4,5,6,28:1200" 4
FLIP_LOCK_DIR="$work/lock" FLIPUI_THEME=dark "$P" 781-lock-screen-wait-dark "3,4,5,6,28:1200" 4
echo password > "$work/mock/flip-lock.status"                     # a password: the field starts on letters
FLIP_LOCK_DIR="$work/lock" "$P" 786-lock-screen-password "3,4,5" 3
FLIP_LOCK_DIR="$work/lock" FLIPUI_THEME=dark "$P" 787-lock-screen-password-dark "3,4,5" 3
# Settings > Notifications, the lock-screen rows; then the outer display while locked with each turned off
echo pin > "$work/mock/flip-lock.status"
lockn="28,7,28,108,108,108,108,28,108"                         # Settings, Notifications, its second row
"$P" 788-settings-lock-notifications "$lockn" 5
FLIPUI_THEME=dark "$P" 789-settings-lock-notifications-dark "$lockn" 5
mkdir -p "$work/lock-sensitive" "$work/lock-hidden"; echo 0 > "$work/lock-sensitive/lock_sensitive"
echo 0 > "$work/lock-hidden/lock_notifications"
FLIP_LOCK_DIR="$work/lock" FLIP_SETTINGS_DIR="$work/lock-sensitive" "$P" 790-outer-locked-no-content "252=1" 3
FLIP_LOCK_DIR="$work/lock" FLIP_SETTINGS_DIR="$work/lock-hidden" "$P" 791-outer-locked-no-notifications "252=1" 3
# Settings > Security > Screen lock with no lock set (an empty FLIP_LOCK_DIR): the choice, then the new PIN
mkdir -p "$work/nolock"; echo none > "$work/mock/flip-lock.status"
sec="28,7,28:900,108,108,108,108,108,108,28:900"
FLIP_LOCK_DIR="$work/nolock" "$P" 782-screen-lock-choose "$sec,28:900" 6
FLIP_LOCK_DIR="$work/nolock" FLIPUI_THEME=dark "$P" 783-screen-lock-choose-dark "$sec,28:900" 6
FLIP_LOCK_DIR="$work/nolock" "$P" 784-screen-lock-new-pin "$sec,28:900,108,28:900,3,4" 8
FLIP_LOCK_DIR="$work/nolock" FLIPUI_THEME=dark "$P" 785-screen-lock-new-pin-dark "$sec,28:900,108,28:900,3,4" 8
echo pin > "$work/mock/flip-lock.status"
# A wrong current PIN when removing the lock: said, and the page stays for another try (stock ConfirmLockPassword)
cp "$work/mock/flip-lock.check" "$work/mock/flip-lock.check.saved"; echo OK > "$work/mock/flip-lock.check"
printf '#exit 1\n' > "$work/mock/flip-lock.clear"
wrong="3,4,5,6:600,28:900,$sec,28:900,103,103,28:900,3,4,5,6:600,28"     # unlock (four digits), ..., None, a code, OK
FLIP_LOCK_DIR="$work/lock" "$P" 847-screen-lock-current-wrong "$wrong" 12
FLIP_LOCK_DIR="$work/lock" FLIPUI_THEME=dark "$P" 848-screen-lock-current-wrong-dark "$wrong" 12
mv "$work/mock/flip-lock.check.saved" "$work/mock/flip-lock.check"; rm -f "$work/mock/flip-lock.clear"
FLIPUI_THEME=dark "$P" 777-contact-ringtone-dark "138,28,139,108,108,108,28:600" 4
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"contact-no-number"* ]]; then
    printf 'FLIPCONTACTS 1\nN 2\nC 1\t0\tMorgan Lee\tmorgan@example.invalid\t\t\n' > "$work/email-contact"
    FLIP_CONTACTS="$work/email-contact" "$P" 230-contact-no-number "138:850,28" 4
    FLIP_CONTACTS="$work/email-contact" FLIPUI_THEME=dark "$P" 231-contact-no-number-dark "138:850,28" 4
fi
"$P" 64-voice-review "30:400,139:400,28:400,139,108,108,108,28:400,28" 5
FLIPUI_THEME=dark "$P" 187-voice-review-dark "30:400,139:400,28:400,139,108,108,108,28:400,28" 5
"$P" 233-voice-discard "30:400,139:400,28:400,139,108,108,108,28:400,28:500,158" 5
FLIPUI_THEME=dark "$P" 234-voice-discard-dark "30:400,139:400,28:400,139,108,108,108,28:400,28:500,48" 5
"$P" 65-voice-options "30:400,139:400,28:400,139,108,108,108,28:400,28:400,139" 5
"$P" 66-about-phone "28,7,28,108,108,108,108,108,108,108,108,28" 5
# About phone's pages (docs/ui/about-phone.md); the addresses are fictional, Bluetooth is off: "Unavailable"
about="28,7,28,108,108,108,108,108,108,108,108,28:600"
"$P" 911-about-hardware "$about,108,28:900" 6                   # About phone: (number), Status, Hardware, Software
FLIPUI_THEME=dark "$P" 912-about-hardware-dark "$about,108,28:900" 6
"$P" 913-about-software "$about,108,108,28:900" 6
FLIPUI_THEME=dark "$P" 914-about-software-dark "$about,108,108,28:900" 6
"$P" 915-about-status "$about,28:900" 6                         # fictional identities (a test IMEI, a made-up ICCID)
FLIPUI_THEME=dark "$P" 916-about-status-dark "$about,28:900" 6
FLIPUI_THEME=dark "$P" 917-about-phone-dark "$about" 6
# Legal info (docs/ui/about-phone.md part 3): the licences, this system's own first, then the packages' (synthetic
# copyright texts in Debian's form, FLIP_LEGAL_DOCS: ui-preview-fixtures.py); a text; the second page of rows; a text
# that cannot be read; no licences at all.
legal="$about,108,108,108,28:900"                                # Status, Hardware, Software, Legal info
legal_more="$legal,$(printf '108:60,%.0s' $(seq 40))28:900"       # down to More, opened
"$P" 1025-legal-info "$legal" 6
FLIPUI_THEME=dark "$P" 1026-legal-info-dark "$legal" 6
"$P" 1027-legal-info-own "$legal,28:900" 7
FLIPUI_THEME=dark "$P" 1028-legal-info-own-dark "$legal,28:900" 7
"$P" 1029-legal-info-package "$legal,108,28:900" 7
FLIPUI_THEME=dark "$P" 1030-legal-info-package-dark "$legal,108,28:900" 7
"$P" 1031-legal-info-more "$legal_more" 10
FLIPUI_THEME=dark "$P" 1032-legal-info-more-dark "$legal_more" 10
chmod 0 "$work/legal-unreadable/flipian/copyright"                  # listed, cannot be read
FLIP_LEGAL_DOCS="$work/legal-unreadable" "$P" 1033-legal-info-unavailable "$legal,28:900" 7
FLIP_LEGAL_DOCS="$work/legal-unreadable" FLIPUI_THEME=dark "$P" 1034-legal-info-unavailable-dark "$legal,28:900" 7
chmod 0644 "$work/legal-unreadable/flipian/copyright"
FLIP_LEGAL_DOCS="$work/no-legal" "$P" 1035-legal-info-none "$legal" 6
FLIP_LEGAL_DOCS="$work/no-legal" FLIPUI_THEME=dark "$P" 1036-legal-info-none-dark "$legal" 6
# The E-Label (docs/ui/regulatory.md): *#07# as typed from Home; its rows, then scrolled to the pictograms (synthetic
# stand-ins, FLIP_REGULATORY: ui-preview-fixtures.py); and when nothing can be read: stock's words, no pictogram.
elabel="0:1500,522:250,523:250,11:250,8:250,523:1500"
"$P" 1019-elabel "$elabel" 5
FLIPUI_THEME=dark "$P" 1020-elabel-dark "$elabel" 5
"$P" 1021-elabel-marks "$elabel,108,108,108,108,108,108,108,108:900" 9
FLIPUI_THEME=dark "$P" 1022-elabel-marks-dark "$elabel,108,108,108,108,108,108,108,108:900" 9
preview_elabel_unavailable() {
 mock_value flip-device-identity.label $'#exit 1\n'
 FLIP_REGULATORY="$work/no-regulatory" "$P" 1023-elabel-unavailable "$elabel,108,108,108,108:900" 7
 FLIP_REGULATORY="$work/no-regulatory" FLIPUI_THEME=dark "$P" 1024-elabel-unavailable-dark "$elabel,108,108,108,108:900" 7
}
isolated_mock preview_elabel_unavailable
# The Vortex V3's label (its FCC grant: docs/ui/regulatory.md): no TCL rows and no pictograms; the serial and IMEI are made up.
preview_elabel_vortex() {
 mock_value flip-device-identity.label $'model\tV3\nfcc_id\t2ADLJ-V3\nserial\t0123456789ABCDEF\nimei\t001010123456789\ncanada_ic\t\nhac\tM4/T3\nsar_head\t0.69 W/kg\nsar_body\t0.79 W/kg at 1.0 cm\npart15\tThis device complies with part 15 of the FCC Rules. Operation is subject to the following two conditions: (1) This device may not cause harmful interference, and (2) this device must accept any interference received, including interference that may cause undesired operation.\n'
 FLIP_REGULATORY="$work/no-regulatory" "$P" 1154-elabel-vortex "$elabel" 5
 FLIP_REGULATORY="$work/no-regulatory" FLIPUI_THEME=dark "$P" 1155-elabel-vortex-dark "$elabel" 5
 FLIP_REGULATORY="$work/no-regulatory" "$P" 1156-elabel-vortex-end "$elabel,108,108,108,108,108,108,108,108:900" 9
 FLIP_REGULATORY="$work/no-regulatory" FLIPUI_THEME=dark "$P" 1157-elabel-vortex-end-dark "$elabel,108,108,108,108,108,108,108,108:900" 9
}
isolated_mock preview_elabel_vortex
"$P" 67-message-delete "30:400,28:400,139:400,108,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 946-message-delete-dark "30:400,28:400,139:400,108,108,108,108,108,108,108,28" 5
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 68-toast-light "$contact_edit,28:600" 3                       # Edit, Save: the toast over the contact
"$P" 69-appearance-dropdown "28,7,28,108,108,108,108,108,28,108,108,28" 5
"$P" 70-dialer-empty "231" 3
FLIPUI_THEME=dark "$P" 947-dialer-empty-dark "231" 3
"$P" 196-dialer-home-symbols "522,523" 3
"$P" 197-dialer-international-prefix "11=1:650,11=0,2,3,4" 4
FLIPUI_THEME=dark "$P" 198-dialer-home-symbols-dark "522,523" 3
FLIPUI_THEME=dark "$P" 199-dialer-international-prefix-dark "11=1:650,11=0,2,3,4" 4

"$P" 71-storage "28,7,28,108,108,108,108,108,108,108,28,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 948-storage-dark "28,7,28,108,108,108,108,108,108,108,28,108,108,108,28" 5
"$P" 72-battery "28,7,28,108,108,108,108,108,108,108,28,108,108,28" 4
FLIPUI_THEME=dark "$P" 949-battery-dark "28,7,28,108,108,108,108,108,108,108,28,108,108,28" 4
FLIPUI_BATTERY_UNKNOWN=1 "$P" 188-battery-unavailable "28,7,28,108,108,108,108,108,108,108,28,108,108,28" 4
FLIPUI_BATTERY_UNKNOWN=1 FLIPUI_THEME=dark "$P" 189-battery-unavailable-dark "28,7,28,108,108,108,108,108,108,108,28,108,108,28" 4
FLIPUI_BATTERY="0:50:Discharging,2500:15:Discharging" "$P" 202-low-battery "28,7,28" 5
FLIPUI_BATTERY="0:50:Discharging,2500:15:Discharging" FLIPUI_THEME=dark "$P" 203-low-battery-dark "28,7,28" 5
FLIPUI_BATTERY="0:50:Discharging,2500:15:Discharging,4000:5:Discharging" "$P" 204-critical-battery "28,7,28" 6
FLIPUI_BATTERY="0:50:Discharging,2500:15:Discharging" "$P" 205-low-battery-cover "252=1" 5
"$P" 73-security "28,7,28,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 950-security-dark "28,7,28,108,108,108,108,108,108,28" 5
"$P" 1327-settings-system "28,7,28,108,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 1328-settings-system-dark "28,7,28,108,108,108,108,108,108,108,28" 5
"$P" 76-shortcuts-empty "48" 3
"$P" 77-shortcuts-add "48,28" 3
FLIPUI_THEME=dark "$P" 281-shortcuts-add-dark "48,28" 3
mkdir -p "$work/shortcut-settings"
printf 'Contacts\n' > "$work/shortcut-settings/shortcuts"
FLIP_SETTINGS_DIR="$work/shortcut-settings" "$P" 282-contacts-shortcut "48" 3
FLIP_SETTINGS_DIR="$work/shortcut-settings" FLIPUI_THEME=dark "$P" 283-contacts-shortcut-dark "48" 3
FLIP_SETTINGS_DIR="$work/shortcut-settings" "$P" 1296-shortcut-options "48,139:600" 4
FLIP_SETTINGS_DIR="$work/shortcut-settings" FLIPUI_THEME=dark "$P" 1297-shortcut-options-dark "48,139:600" 4
"$P" 78-compose-options "30:400,139:400,28:400,139" 4
FLIPUI_THEME=dark "$P" 951-compose-options-dark "30:400,139:400,28:400,139" 4
# A carrier whose stock CarrierConfig has allowAttachAudio false (Verizon and the operators on it): no Voice note.
printf '{"allowAttachAudio": false}\n' > "$work/carrier-no-audio.json"
FLIP_CARRIER_CONFIG="$work/carrier-no-audio.json" "$P" 1045-compose-options-no-audio "30:400,139:400,28:400,139" 4
FLIP_CARRIER_CONFIG="$work/carrier-no-audio.json" FLIPUI_THEME=dark "$P" 1046-compose-options-no-audio-dark "30:400,139:400,28:400,139" 4
# D24: a page that loads with nothing to show yet: the loading dash, and only the keys that act (New, Back).
FLIPUI_MOCK_DELAY_MS=4000 "$P" 300-messages-loading "30" 3
FLIPUI_MOCK_DELAY_MS=4000 FLIPUI_THEME=dark "$P" 301-messages-loading-dark "30" 3
FLIPUI_MOCK_DELAY_MS=3000 "$P" 302-conversation-loading "30:3500,28" 6
FLIPUI_MOCK_DELAY_MS=3000 FLIPUI_THEME=dark "$P" 303-conversation-loading-dark "30:3500,28" 6
# The composer takes typing at once while its draft loads; Options and Send wait for the draft (D21, D24).
FLIPUI_MOCK_DELAY_MS=3000 "$P" 304-compose-typing-while-loading "30:3500,139:300,28:300,3,6,6:300" 6
FLIPUI_MOCK_DELAY_MS=3000 FLIPUI_THEME=dark "$P" 305-compose-typing-while-loading-dark "30:3500,139:300,28:300,3,6,6:300" 6
# A saved draft that arrives after typing began is offered, never merged into what was typed.
FLIPUI_MOCK_DELAY_MS=3000 "$P" 306-saved-draft-question "30:3500,139:300,28:300,3,6,6:300" 9
FLIPUI_MOCK_DELAY_MS=3000 FLIPUI_THEME=dark "$P" 307-saved-draft-question-dark "30:3500,139:300,28:300,3,6,6:300" 9
# Share: the item alone in a new message at once, whatever draft is saved.
FLIPUI_MOCK_DELAY_MS=3000 "$P" 308-share-while-draft-loads "28:400,9:400,28:3500,139:600,28:300" 7
FLIPUI_MOCK_DELAY_MS=3000 FLIPUI_THEME=dark "$P" 309-share-while-draft-loads-dark "28:400,9:400,28:3500,139:600,28:300" 7
# The draft could not be read: said, and the composer works.
cp "$work/mock/flip-message.draft-ui" "$work/mock/draft.saved"
printf '#exit 1\n' > "$work/mock/flip-message.draft-ui"
"$P" 310-compose-draft-unavailable "30:400,139:400,28:400" 3
FLIPUI_THEME=dark "$P" 311-compose-draft-unavailable-dark "30:400,139:400,28:400" 3
cp "$work/mock/draft.saved" "$work/mock/flip-message.draft-ui"
# Typing left before an earlier draft read is back, kept apart from the saved draft (after Cancel on the question).
printf 'session\tnew~%032d\t+15550100105\tCall me when you land\t\t\n' 7 >> "$work/mock/flip-message.draft-ui"
"$P" 312-compose-typing-recovered "30:400,139:400,28:600,48:600" 3
FLIPUI_THEME=dark "$P" 313-compose-typing-recovered-dark "30:400,139:400,28:600,48:600" 3
cp "$work/mock/draft.saved" "$work/mock/flip-message.draft-ui"

cp "$work/mock/flip-message.threads-ui" "$work/mock/threads.saved"
: > "$work/mock/flip-message.threads-ui"
"$P" 79-empty-messages "30" 3
FLIPUI_THEME=dark "$P" 952-empty-messages-dark "30" 3
# Messages > Options > Settings (stock Messaging settings: Auto-retrieve, Roaming auto-retrieve), from the empty list's
# Options (New, Settings)
"$P" 1047-empty-messages-options "30:1200,139" 3
"$P" 1048-messaging-settings "30:1200,139:800,108:400,28" 4
FLIPUI_THEME=dark "$P" 1049-messaging-settings-dark "30:1200,139:800,108:400,28" 4
cp "$work/mock/threads.saved" "$work/mock/flip-message.threads-ui"
cp "$work/contacts" "$work/contacts.saved"
printf 'FLIPCONTACTS 1\nN 1\n' > "$work/contacts"
"$P" 80-empty-contacts "138" 3
cp "$work/contacts.saved" "$work/contacts"
cp "$work/mock/flip-call-log.list-ui" "$work/mock/calls.saved"
: > "$work/mock/flip-call-log.list-ui"
"$P" 81-empty-calls "231,139" 3
FLIPUI_THEME=dark "$P" 953-empty-calls-dark "231,139" 3
cp "$work/mock/calls.saved" "$work/mock/flip-call-log.list-ui"
mkdir -p "$work/empty-files"
FLIP_FILE_ROOT="$work/empty-files" "$P" 82-empty-files "28,6,28,28" 3
cp "$work/mock/flip-message.unread-count" "$work/mock/unread.saved"
cp "$work/mock/flip-call-log.count" "$work/mock/missed.saved"
cp "$work/mock/flip-call-log.missed-newest" "$work/mock/missed-newest.saved"
cp "$work/mock/flip-message.notifications-ui" "$work/mock/notices.saved"
printf '0\n' > "$work/mock/flip-message.unread-count"
printf '0\n' > "$work/mock/flip-call-log.count"
printf '0\t\t0\t\n' > "$work/mock/flip-call-log.missed-newest"
: > "$work/mock/flip-message.notifications-ui"
"$P" 83-empty-notifications "139" 3
FLIPUI_THEME=dark "$P" 954-empty-notifications-dark "139" 3
FLIPUI_BATTERY_UNKNOWN=1 "$P" 190-home-battery-unavailable "252=1:400,252=0" 3
cp "$work/mock/unread.saved" "$work/mock/flip-message.unread-count"
cp "$work/mock/missed.saved" "$work/mock/flip-call-log.count"
cp "$work/mock/missed-newest.saved" "$work/mock/flip-call-log.missed-newest"
cp "$work/mock/notices.saved" "$work/mock/flip-message.notifications-ui"


# Inline media, shared Share flow and the common search control in each collection.
cp "$work/mock/flip-message.thread-ui" "$work/mock/thread.saved"
python3 - "$work" <<'FIXTURE'
from pathlib import Path
import sys
r=Path(sys.argv[1]);p=r/'mock/flip-message.thread-ui'
rows=p.read_text().replace('Photo from our walk','Listen to this').replace('image/png\tPhoto.png\t'+str(r/'sample.png'),'audio/mp4\tVoice.m4a\t'+str(r/'voice.m4a'))
p.write_text(rows)
FIXTURE
"$P" 84-inline-voice "30:400,28" 4
FLIPUI_THEME=dark "$P" 85-inline-voice-dark "30:400,28" 4
cp "$work/mock/thread.saved" "$work/mock/flip-message.thread-ui"
# Picture messages as stock MessageListItem shows them: two and three photos (the first shown, how many said), a
# video's first frame under a play mark, a video whose frame cannot be made (the mark alone), and OK on three photos
# (the viewer, one after another). Synthetic pictures drawn here; the thumbnails are the worker's 140 px ones.
preview_picture_messages() {
 python3 - "$work" "$FLIPUI_MOCK" <<'FIXTURE'
from pathlib import Path
import sys
from PIL import Image, ImageDraw
work,mock=Path(sys.argv[1]),Path(sys.argv[2]);cache=work/'cache'/('9'*32);parts=work/'mms';parts.mkdir(exist_ok=True)
scenes=[('#c7deee','#ffe3a2','#5b8ca8','#39546b'),('#f4d6aa','#e99067','#b87766','#714f69'),('#d8e8de','#f1cf83','#759981','#375f65'),
        ('#1d2430','#88b4ff','#3e597c','#aeb6c2'),('#e7d9f2','#f6b26b','#8e7cc3','#4c3c6e'),('#9fc5e8','#ffffff','#6aa84f','#38761d')]
thumbs=[]
for i,(sky,sun,back,front) in enumerate(scenes):
    art=Image.new('RGBA',(140,140),sky);d=ImageDraw.Draw(art)
    d.ellipse((20+i*9,14,64+i*9,58),fill=sun);d.polygon([(0,140),(40+i*6,52),(140,140)],fill=back);d.polygon([(46,140),(110-i*4,78),(140,140)],fill=front)
    if i==5:d.rectangle((58,96,82,140),fill='#5b3a1e');d.ellipse((40,58,100,112),fill='#38761d')       # the video's park
    name=f'thumb-{0xc00000+i:032x}.bgra';(cache/name).write_bytes(art.tobytes('raw','BGRA'))
    decoded=work/f'mms-view-{i}.bgra';decoded.write_bytes(art.resize((640,640)).tobytes('raw','BGRA'))      # the viewer's
    (mock/f'flip-media.prepare.part-{i:02d}.jpg').write_text(f'image/jpeg\t{decoded}\t\t0\t\t\n')
    thumbs.append((parts/(f'part-{i:02d}'+('.3gp' if i==5 else '.jpg')),cache/name))
rows='\n'.join(f'{src}\t{thumb}\t0\t\t\t' for src,thumb in thumbs)+'\n'
(mock/'flip-media.thumbnails').write_text(rows)
(mock/'thumbnails.no-frame').write_text(rows.replace(f'{thumbs[5][0]}\t{thumbs[5][1]}\t0',f'{thumbs[5][0]}\t\t1'))
sent,got,video='1'*32,'2'*32,'3'*32
def part(mid,i,kind):return f'{mid}\tpart\t{kind}\t\t{thumbs[i][0]}\t\n'
(mock/'thread.photos').write_text(f'{sent}\toutgoing\tDelivered\t10:20 AM\t+15550100100\t\n'+part(sent,0,'image/jpeg')+part(sent,1,'image/jpeg')
    +f'{got}\tincoming\tRead\t10:24 AM\t+15550100100\tThree from the walk\n'+''.join(part(got,i,'image/jpeg') for i in (2,3,4)))
(mock/'thread.video').write_text(f'{sent}\toutgoing\tDelivered\t10:20 AM\t+15550100100\tSee you at the park.\n'
    +f'{video}\tincoming\tRead\t10:24 AM\t+15550100100\tFrom the park\n'+part(video,5,'video/3gpp'))
(mock/f'flip-message.parts-ui.{got}').write_text(''.join(f'{n}\timage/jpeg\t1024\tPhoto {n+1}.jpg\t{thumbs[i][0]}\t\n' for n,i in enumerate((2,3,4))))
FIXTURE
 cp "$FLIPUI_MOCK/thread.photos" "$FLIPUI_MOCK/flip-message.thread-ui"
 "$P" 1037-conversation-photos "30:400,28" 4
 FLIPUI_THEME=dark "$P" 1038-conversation-photos-dark "30:400,28" 4
 "$P" 1039-conversation-photos-viewer "30:400,28:1500,28:1500" 5
 "$P" 1044-conversation-photos-sent "30:400,28:1500,103:600" 5           # Up: the two photos sent, without text
 cp "$FLIPUI_MOCK/thread.video" "$FLIPUI_MOCK/flip-message.thread-ui"
 "$P" 1040-conversation-video "30:400,28" 4
 FLIPUI_THEME=dark "$P" 1041-conversation-video-dark "30:400,28" 4
 cp "$FLIPUI_MOCK/thumbnails.no-frame" "$FLIPUI_MOCK/flip-media.thumbnails"
 "$P" 1042-conversation-video-no-frame "30:400,28" 4
 FLIPUI_THEME=dark "$P" 1043-conversation-video-no-frame-dark "30:400,28" 4
}
isolated_mock preview_picture_messages
cp "$work/mock/flip-media.gallery-demo" "$work/mock/flip-media.list.gallery"
"$P" 86-gallery-share "28,9,28:400,139" 4
"$P" 87-photo-share "28,9,28:400,28:400,139" 5
"$P" 88-share-draft-confirm "28,9,28:400,139:400,28" 5
"$P" 89-share-compose "28,9,28:400,139:400,28:400,28" 5
"$P" 90-files-options "28,6,28,28,108:400,139" 4
"$P" 91-messages-search "30:400,3" 4
"$P" 92-calls-search "231,139:400,3" 4
"$P" 93-files-search "28,6,28,28:400,8" 4
"$P" 94-settings-search "28,7,28,4,5" 4
"$P" 95-search-no-matches "30:400,10,10" 4
FLIPUI_THEME=dark "$P" 96-settings-search-dark "28,7,28,4,5" 4
# Rows of other pages, found from the main list with their page's name ("vib"); one opened there, the focus on it ("bri")
"$P" 1329-settings-search-pages "28,7,28:900,9,5,3:600" 5
FLIPUI_THEME=dark "$P" 1330-settings-search-pages-dark "28,7,28:900,9,5,3:600" 5
"$P" 1331-settings-search-opened "28,7,28:900,3,8,5:600,28:900" 6
FLIPUI_THEME=dark "$P" 97-search-empty-dark "30:400,10,10" 4

FLIPUI_THEME=dark "$P" 98-share-confirm-dark "28,9,28:400,139:400,28" 5
FLIPUI_THEME=dark "$P" 99-gallery-share-dark "28,9,28:400,139" 4
FLIPUI_THEME=dark "$P" 100-files-search-dark "28,6,28,28:400,8" 4
FLIPUI_THEME=dark "$P" 101-messages-search-dark "30:400,3" 4
FLIPUI_THEME=dark "$P" 102-calls-search-dark "231,139:400,3" 4
FLIPUI_THEME=dark "$P" 103-files-options-dark "28,6,28,28,108:400,139" 4
FLIPUI_THEME=dark "$P" 104-photo-share-dark "28,9,28:400,28:400,139" 5
FLIPUI_THEME=dark "$P" 105-share-compose-dark "28,9,28:400,139:400,28:400,28" 5

# File actions shared by Files and Gallery (Rename, Details, Delete); nothing is deleted by these captures.
"$P" 106-file-rename "28,6,28,28,108:400,139:400,108,28" 5
"$P" 107-file-details "28,6,28,28,108:400,139:400,108,108,28" 5
"$P" 108-file-delete "28,6,28,28,108:400,139:400,108,108,108,108,28" 5
# Select (stock FileManager "Select file(s)") on the shared multi-select: a file ticked, then its Options
"$P" 839-files-select "28,6,28,28,108:400,139:400,108,108,108:300,28:900,28:600" 7
FLIPUI_THEME=dark "$P" 840-files-select-dark "28,6,28,28,108:400,139:400,108,108,108:300,28:900,28:600" 7
"$P" 841-files-select-options "28,6,28,28,108:400,139:400,108,108,108:300,28:900,28:600,139" 8
"$P" 842-files-select-photo "28,6,28,28,108:400,139:400,108,108,108:300,28:900,108:300,28:600" 8   # a photo's row ticked
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 109-photo-details "28,9,28:400,139:400,108,28" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 110-photo-delete "28,9,28:400,139:400,108,108,108,108,108,108,108,28" 5
FLIPUI_THEME=dark "$P" 111-file-rename-dark "28,6,28,28,108:400,139:400,108,28" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 112-photo-details-dark "28,9,28:400,139:400,108,28" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 113-photo-delete-dark "28,9,28:400,139:400,108,108,108,108,108,108,108,28" 5
# Select (stock Gallery multi-select) on the shared multi-select: two photos ticked (a badge), their Options, Delete
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 843-gallery-select "28,9,28:400,139:400,108,108,108,108,108,108:300,28:900,28:400,106:300,28:600" 7
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 844-gallery-select-dark "28,9,28:400,139:400,108,108,108,108,108,108:300,28:900,28:400,106:300,28:600" 7
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 845-gallery-select-options "28,9,28:400,139:400,108,108,108,108,108,108:300,28:900,28:400,106:300,28:600,139" 8
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 846-gallery-select-delete "28,9,28:400,139:400,108,108,108,108,108,108:300,28:900,28:400,106:300,28:600,139:400,108,108:300,28:600" 8
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 858-gallery-select-share "28,9,28:400,139:400,108,108,108,108,108,108:300,28:900,28:400,106:300,28:600,139:400,108:300,28:1500,48:900" 10   # Share; the fixture's saved draft is declined
# Favourites (stock JrdGallery): Mark as favourite in a photo's Options, View favourites, the favourites grid.
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 760-gallery-options-favourite "28,9,28:400,139" 4
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 761-gallery-favourites "28,9,28:400,139:400,108,108,108,108,108,28:900" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 762-gallery-favourites-dark "28,9,28:400,139:400,108,108,108,108,108,28:900" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 763-favourite-options "28,9,28:400,139:400,108,108,108,108,108,28:900,139" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 764-photo-favourite-options "28,9,28:400,139:400,108,108,108,108,108,28:1500,28:2000,139:600" 8
cp "$work/mock/flip-media.favourites" "$work/favourites.saved"; printf '\tmeta\t0\t0\t0\t\n' > "$work/mock/flip-media.favourites"
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 765-gallery-favourites-empty "28,9,28:400,139:400,108,108,108,108,108,28:900" 5
cp "$work/favourites.saved" "$work/mock/flip-media.favourites"

FLIPUI_RENAME_PLAIN=1 "$P" 114-rename-unavailable "28,6,28,28,108:400,139:400,108,28:400,3:500,28" 5
FLIPUI_THEME=dark FLIPUI_RENAME_PLAIN=1 "$P" 115-rename-unavailable-dark "28,6,28,28,108:400,139:400,108,28:400,3:500,28" 5
cp -a "$work/files" "$work/files-before-sync"
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_FILE_SYNC_FAIL=1 "$P" 116-file-sync-failed "28,6,28,28,108:400,139:400,108,108,108,108,28,139" 5
rm -rf "$work/files";cp -a "$work/files-before-sync" "$work/files"
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark FLIPUI_FILE_SYNC_FAIL=1 "$P" 117-file-sync-failed-dark "28,6,28,28,108:400,139:400,108,108,108,108,28,139" 5

FLIPUI_WRITE_FAIL=1 "$P" 118-settings-save-failed "28,7,28,108,108,108,108,108,28,108,108,28,108,28" 5
FLIPUI_THEME=dark FLIPUI_WRITE_FAIL=1 "$P" 119-settings-save-failed-dark "28,7,28,108,108,108,108,108,28,108,108,28,103,28" 5

FLIPUI_WIFI_ADDRESS=192.0.2.23 "$P" 120-wifi-details "28,7,28,28,108,108,28:700,28" 5     # a documentation address
# a network this phone cannot join (WPA3 only): Details names the kind, nothing asks for a password
"$P" 906-wifi-not-supported "28,7,28,28,108,108,28:700,108,108,108,108,28:500" 5
FLIPUI_THEME=dark "$P" 907-wifi-not-supported-dark "28,7,28,28,108,108,28:700,108,108,108,108,28:500" 5
FLIPUI_THEME=dark "$P" 121-wifi-dark "28,7,28,28,108,108,28" 4
"$P" 122-wifi-saved "28,7,28,28,108,108,28:700,108,108,108" 5
"$P" 206-wifi-forget-options "28,7,28,28,108,108,28:700,108,108,108,139" 5
"$P" 207-wifi-forget-confirm "28,7,28,28,108,108,28:700,108,108,108,139,108,108,28" 6
FLIPUI_THEME=dark "$P" 208-wifi-forget-confirm-dark "28,7,28,28,108,108,28:700,108,108,108,139,108,108,28" 6
FLIPUI_WIFI_ADDRESS=192.0.2.23 FLIPUI_THEME=dark "$P" 209-wifi-details-dark "28,7,28,28,108,108,28:700,28" 5
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",210-call-answering,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",211-call-answering-dark,"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_call_answer_device.c" "$work/call-answer-preview" apps
 FLIPUI_CALL_ANSWER_PREVIEW=1 FLIP_UI_PREVIEW_BINARY="$work/call-answer-preview" "$P" 210-call-answering "" 2
 FLIPUI_THEME=dark FLIPUI_CALL_ANSWER_PREVIEW=1 FLIP_UI_PREVIEW_BINARY="$work/call-answer-preview" "$P" 211-call-answering-dark "" 2
fi
cp "$work/mock/flip-wifi.scan" "$work/wifi-scan"
printf '%s\n' '-50	436166c3a9204e6574	secured	new	-	Café Net' '-65	6261636b5c783431	secured	new	-	back\x41' > "$work/mock/flip-wifi.scan"
"$P" 123-wifi-literal-names "28,7,28,28,108,108,28" 4
: > "$work/mock/flip-wifi.scan"
"$P" 124-wifi-empty "28,7,28,28,108,108,28" 4
cp "$work/wifi-scan" "$work/mock/flip-wifi.scan"
FLIPUI_MOCK_DELAY_MS=2000 "$P" 125-wifi-scanning "28,7,28,28,108,108,28" 3

if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",126-loading-overlay,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",127-camera-loading,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",128-loading-overlay-dark,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",129-camera-loading-dark,"* ]]; then
    "$R/tools/build-ui-fixture.sh" "$R/tests/ui_loading_device.c" "$work/loading-preview" camera
    FLIPUI_LOADING_PREVIEW=busy FLIP_UI_PREVIEW_BINARY="$work/loading-preview" "$P" 126-loading-overlay "" 3
    FLIPUI_LOADING_PREVIEW=camera FLIP_UI_PREVIEW_BINARY="$work/loading-preview" "$P" 127-camera-loading "" 3
    FLIPUI_THEME=dark FLIPUI_LOADING_PREVIEW=busy FLIP_UI_PREVIEW_BINARY="$work/loading-preview" "$P" 128-loading-overlay-dark "" 3
    FLIPUI_THEME=dark FLIPUI_LOADING_PREVIEW=camera FLIP_UI_PREVIEW_BINARY="$work/loading-preview" "$P" 129-camera-loading-dark "" 3
    if "$R/tools/ui-preview-owner.sh" loading-motion.gif; then
        python3 "$R/tools/ui-loading-motion.py" "$work/loading-preview" "$out/loading-motion.gif"
    fi
fi

# a run into another folder (FLIP_UI_PREVIEW_OUT: a parallel shard) leaves docs/ alone; the parallel runner copies it
[ -n "${FLIP_UI_PREVIEW_OUT:-}" ] || cp "$R/docs/ui/02-apps.png" "$R/docs/preview-flip-menu-qemu.png"

# Image collection cursor, including crossing the first Gallery page and decoder failure.
cp "$work/mock/flip-media.gallery-page-0" "$work/mock/flip-media.list.gallery"
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 130-gallery-next "28,9,28:400,28:700,106" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 131-gallery-next-dark "28,9,28:400,28:700,106" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 132-gallery-previous-end "28,9,28:400,28:700,105" 5
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_MOCK_DELAY_MS=3000 "$P" 224-photo-loading "28,9,28:4000,28:600" 6
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_MOCK_DELAY_MS=3000 FLIPUI_THEME=dark "$P" 225-photo-loading-dark "28,9,28:4000,28:600" 6
first_gallery=$(python3 - "$work/mock/flip-media.gallery-page-0" <<'PY'
from pathlib import Path
import sys
print(Path(Path(sys.argv[1]).read_text().splitlines()[1].split('\t')[0]).name)
PY
)
printf 'invalid\n' > "$work/mock/flip-media.prepare.$first_gallery"
gallery_fixture
FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 133-gallery-image-unavailable "28,9,28:400,28" 5
FLIPUI_THEME=dark "$P" 134-gallery-image-unavailable-dark "28,9,28:400,28" 5

# A real pending notification on the shared shell; fixture changes only synthetic incoming rows.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",1240-message-stack,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",1241-message-stack-dark,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",135-message-headsup,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",136-message-headsup-dark,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",137-outer-message-preview,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",138-message-notifications,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",139-message-private-preview,"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_notifications_device.c" "$work/notice-preview" apps message_notifications
 export FLIP_UI_PREVIEW_EVERY_SHARD=1   # its fixture binary saves fixtures that later captures read: every shard runs these
 FLIPUI_NOTICE_PREVIEW=headsup FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 135-message-headsup "" 3
 FLIPUI_THEME=dark FLIPUI_NOTICE_PREVIEW=headsup FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 136-message-headsup-dark "" 3
 FLIPUI_NOTICE_PREVIEW=stack FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 1240-message-stack "" 3
 FLIPUI_THEME=dark FLIPUI_NOTICE_PREVIEW=stack FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 1241-message-stack-dark "" 3
 FLIPUI_NOTICE_PREVIEW=outer FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 137-outer-message-preview "" 3
 FLIPUI_NOTICE_PREVIEW=list FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 138-message-notifications "" 3
 FLIPUI_NOTICE_PRIVATE=1 FLIPUI_NOTICE_PREVIEW=headsup FLIP_UI_PREVIEW_BINARY="$work/notice-preview" "$P" 139-message-private-preview "" 3
 unset FLIP_UI_PREVIEW_EVERY_SHARD
fi

"$P" 140-message-preview-setting "28,7,28,108,108,108,108,28,108,108" 5     # Settings, Notifications, Message previews
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",141-message-notifications-dark,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",142-message-notifications-empty,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",143-message-notifications-empty-dark,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",144-message-notifications-unavailable,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",145-message-notifications-unavailable-dark,"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_notifications_device.c" "$work/notice-state-preview" apps message_notifications
 export FLIP_UI_PREVIEW_EVERY_SHARD=1   # its fixture binary saves fixtures that later captures read: every shard runs these
 FLIPUI_THEME=dark FLIPUI_NOTICE_PREVIEW=list FLIP_UI_PREVIEW_BINARY="$work/notice-state-preview" "$P" 141-message-notifications-dark "" 3
 FLIPUI_NOTICE_PREVIEW=empty FLIP_UI_PREVIEW_BINARY="$work/notice-state-preview" "$P" 142-message-notifications-empty "" 3
 FLIPUI_THEME=dark FLIPUI_NOTICE_PREVIEW=empty FLIP_UI_PREVIEW_BINARY="$work/notice-state-preview" "$P" 143-message-notifications-empty-dark "" 3
 FLIPUI_NOTICE_PREVIEW=unavailable FLIP_UI_PREVIEW_BINARY="$work/notice-state-preview" "$P" 144-message-notifications-unavailable "" 3
 FLIPUI_THEME=dark FLIPUI_NOTICE_PREVIEW=unavailable FLIP_UI_PREVIEW_BINARY="$work/notice-state-preview" "$P" 145-message-notifications-unavailable-dark "" 3
 unset FLIP_UI_PREVIEW_EVERY_SHARD
fi

if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *",146-camera-saving,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",147-camera-saving-light,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",148-camera-saved,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",149-camera-photo-not-saved,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",150-camera-photo-not-confirmed,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",151-camera-shutter,"* || ",$FLIP_UI_PREVIEW_SCREENS," == *",155-camera-storage-full,"* ]]; then
 "$R/tools/ui-previews-camera.sh"
fi

if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-volume-"* || ",$FLIP_UI_PREVIEW_SCREENS," == *"-sound-"* ]]; then
 "$R/tools/ui-volume-test.sh" previews
fi

# Carrier exchanges: real Service component and shared input/pages; synthetic text, no network.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"service-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_service_device.c" "$work/service-preview" service
 export SERVICE_TEST_DIR="$work"
 export FLIP_UI_PREVIEW_EVERY_SHARD=1   # its fixture binary saves fixtures that later captures read: every shard runs these
 SERVICE_PREVIEW=sending FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 156-service-sending "" 3
 SERVICE_PREVIEW=answer FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 157-service-answer "" 3
 SERVICE_PREVIEW=question FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 158-service-question "" 3
 SERVICE_PREVIEW=long FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 159-service-long "" 3
 SERVICE_PREVIEW=unsupported FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 160-service-unsupported "" 3
 FLIPUI_THEME=dark SERVICE_PREVIEW=sending-dark FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 161-service-sending-dark "" 3
 FLIPUI_THEME=dark SERVICE_PREVIEW=answer-dark FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 162-service-answer-dark "" 3
 FLIPUI_THEME=dark SERVICE_PREVIEW=question-dark FLIP_UI_PREVIEW_BINARY="$work/service-preview" "$P" 163-service-question-dark "" 3
 unset FLIP_UI_PREVIEW_EVERY_SHARD
fi

# SIM PIN / PUK: the real unlock screen, Settings rows and emergency dialer against a simulated SIM behind a stand-in
# adapter (tests/ui_sim_lock_device.c); synthetic codes, every digit masked. Its own status file, published under the
# preview radio's PID (a live flip-rild), so the shared one is not touched.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"sim-lock-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_sim_lock_device.c" "$work/sim-lock-preview" apps service sim_lock
 mkdir -p "$work/sim-lock-settings"
 number=850
 for pose in pin pin-typed pin-wrong pin-last sending puk puk-mismatch puk-confirm puk-wrong emergency unusable \
             settings-on settings-pin-wrong settings-nosim settings-unavailable; do
  for theme in light dark; do
   name="$number-sim-lock-$pose"; [ "$theme" = light ] || name="$name-dark"
   FLIP_UI_PREVIEW_SCRATCH="$work/sim-lock.status" \
   FLIPUI_THEME=$theme SIM_LOCK_PREVIEW=$pose SIM_LOCK_RILD_PID=$radio_pid FLIPUI_MODEM_STATUS="$work/sim-lock.status" \
    FLIP_SETTINGS_DIR="$work/sim-lock-settings" FLIP_UI_PREVIEW_BINARY="$work/sim-lock-preview" "$P" "$name" "" 30
   number=$((number + 1))
  done
 done
fi

# Dialer policy failures use the actual Dialer -> classifier path; no network call/code.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"dialer-service-"* || ",$FLIP_UI_PREVIEW_SCREENS," == *"dialer-policy-"* || ",$FLIP_UI_PREVIEW_SCREENS," == *"-voicemail-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/gui_dial_device.c" "$work/dial-preview" apps service
 export FLIP_DIAL_POLICY="$work/dial-policy"
 export FLIP_UI_PREVIEW_EVERY_SHARD=1   # its fixture binary saves fixtures that later captures read: every shard runs these
 DIAL_PREVIEW=unsupported FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" 164-dialer-service-unsupported "" 1
 FLIPUI_THEME=dark DIAL_PREVIEW=unsupported FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" 165-dialer-service-unsupported-dark "" 1
 DIAL_PREVIEW=unknown-policy FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" 166-dialer-policy-unavailable "" 1
 FLIPUI_THEME=dark DIAL_PREVIEW=unknown-policy FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" 167-dialer-policy-unavailable-dark "" 1
 for screen in 320:loading 322:empty 324:unavailable; do
  number=${screen%:*}; pose=${screen#*:}
  DIAL_PREVIEW="voicemail-$pose" FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" "$number-voicemail-$pose" "" 2
  FLIPUI_THEME=dark DIAL_PREVIEW="voicemail-$pose" FLIP_UI_PREVIEW_BINARY="$work/dial-preview" "$P" "$((number + 1))-voicemail-$pose-dark" "" 2
 done
 unset FLIP_UI_PREVIEW_EVERY_SHARD
fi

# Page-owned busy states and failed power admission, explicitly held fake transport.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"busy-"* || ",$FLIP_UI_PREVIEW_SCREENS," == *"-bluetooth-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_busy_device.c" "$work/busy-preview" apps shell
 FLIPUI_BUSY_PREVIEW=scan FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 168-busy-scan "" 2
 FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW=scan FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 169-busy-scan-dark "" 2
 FLIPUI_BUSY_PREVIEW=composer FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 170-busy-composer "" 2
 FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW=composer FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 171-busy-composer-dark "" 2
 FLIPUI_BUSY_PREVIEW=power-failed FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 172-busy-power-failed "" 1
 FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW=power-failed FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 173-busy-power-failed-dark "" 1
 FLIPUI_BUSY_PREVIEW=bt-on FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 174-busy-bluetooth-on "" 2
 FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW=bt-on FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 175-busy-bluetooth-on-dark "" 2
 FLIPUI_BUSY_PREVIEW=scan-stopped FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 176-busy-scan-stopped "" 2
 FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW=scan-stopped FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" 177-busy-scan-stopped-dark "" 2
 for screen in 286:list 288:options 290:forget 292:empty 294:unavailable 296:not-saved 298:unreachable 1068:saved 1070:saved-options 1072:saved-changed 1074:saved-empty; do
  number=${screen%:*}; scene=${screen#*:}
  FLIPUI_BUSY_PREVIEW="bt-$scene" FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" "$number-bluetooth-$scene" "" 2
  FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW="bt-$scene" FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" "$((number + 1))-bluetooth-$scene-dark" "" 2
 done
 share_scenes() {        # a phone that can send over Bluetooth
  mock_value flip-bt-receive ""
  for screen in 1076:share 1078:send-to 1080:send-to-empty; do
   number=${screen%:*}; scene=${screen#*:}
   FLIPUI_BUSY_PREVIEW="bt-$scene" FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" "$number-bluetooth-$scene" "" 2
   FLIPUI_THEME=dark FLIPUI_BUSY_PREVIEW="bt-$scene" FLIP_UI_PREVIEW_BINARY="$work/busy-preview" "$P" "$((number + 1))-bluetooth-$scene-dark" "" 2
  done
 }
 isolated_mock share_scenes
fi

# In-call keypad with fixture transport. No digits ever reach the radio.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"call-keypad"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_dtmf_device.c" "$work/dtmf-preview" apps call_tones
 FLIPUI_CALL_TONES_PREVIEW=1 FLIP_UI_PREVIEW_BINARY="$work/dtmf-preview" "$P" 180-call-keypad "" 2
 FLIPUI_THEME=dark FLIPUI_CALL_TONES_PREVIEW=1 FLIP_UI_PREVIEW_BINARY="$work/dtmf-preview" "$P" 181-call-keypad-dark "" 2
fi

# Settings entry and the actual Home renderer with private wallpaper records.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"wallpaper"* ]]; then
 export FLIP_STOCK_MEDIA="$R/build/rootfs-overlay/usr/share/flip"
 waypoint="28,7,28,108,108,108,108,108,28,108,108,108,28"
 FLIP_WALLPAPER_STATE="$work/wallpaper" "$P" 182-wallpaper-settings "$waypoint" 5
 FLIPUI_THEME=dark FLIP_WALLPAPER_STATE="$work/wallpaper" "$P" 183-wallpaper-settings-dark "$waypoint" 5
 FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIP_WALLPAPER_STATE="$work/wallpaper" "$P" 184-home-ocean-wallpaper "$waypoint,108,28,116" 6
 python3 - "$work" <<'FIXTURE'
from pathlib import Path
from PIL import Image, ImageOps
import sys
root = Path(sys.argv[1])
source = Image.open(root / "sample.png").convert("RGBA")
frame = ImageOps.fit(source, (240, 272))
(root / "wallpaper-photo").write_bytes(frame.tobytes("raw", "BGRA").translate(bytes(i//4 for i in range(256))))
FIXTURE
 FLIP_WALLPAPER_STATE="$work/wallpaper-photo" "$P" 185-home-photo-wallpaper "" 2
 printf '4\n' > "$work/wallpaper-earthrise"
 printf '5\n' > "$work/wallpaper-alpenglow"
 printf '6\n' > "$work/wallpaper-desert"
 FLIP_WALLPAPER_STATE="$work/wallpaper-earthrise" "$P" 239-home-earthrise-wallpaper "" 2
 FLIPUI_THEME=dark FLIP_WALLPAPER_STATE="$work/wallpaper-alpenglow" "$P" 240-home-alpenglow-wallpaper-dark "" 2
 FLIP_WALLPAPER_STATE="$work/wallpaper-desert" "$P" 241-home-desert-night-wallpaper "" 2
 FLIP_WALLPAPER_STATE="$work/wallpaper-earthrise" "$P" 242-stock-wallpaper-choices "$waypoint,108,108" 5
 FLIPUI_THEME=dark FLIP_WALLPAPER_STATE="$work/wallpaper-alpenglow" "$P" 243-stock-wallpaper-choices-dark "$waypoint,108" 5
 FLIP_STOCK_MEDIA="$work/missing" FLIP_WALLPAPER_STATE="$work/wallpaper-missing" "$P" 244-stock-wallpaper-unavailable "$waypoint,108,108,108,108,28:1800" 5
fi

# Row-specific actions. Synthetic rows with no secondary or primary action.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"row-action-"* ]]; then
 mkdir "$work/files/Albums"
 {
    count=$(wc -l < "$work/mock/flip-media.gallery-demo")
    printf '\tmeta\t0\t0\t%d\t\n' "$count"
    printf '/var/lib/flip/media/DCIM/Camera/Trip\tdirectory\t0\tTrip\t\t\n'
    tail -n +2 "$work/mock/flip-media.gallery-demo"
 } > "$work/mock/flip-media.list.gallery"
 printf '%032d\tincoming\tMissed\t10:30 AM\t\t\n' 3 > "$work/mock/flip-call-log.list-ui"
 : > "$work/mock/flip-message.thread-ui"
 "$P" 253-row-action-file-folder "28,6,28,28:600" 4
 FLIPUI_THEME=dark "$P" 254-row-action-file-folder-dark "28,6,28,28:600" 4
 "$P" 255-row-action-gallery-folder "28,9,28:900" 4
 FLIPUI_THEME=dark "$P" 256-row-action-gallery-folder-dark "28,9,28:900" 4
 "$P" 257-row-action-withheld-caller "231:600,139:900" 4
 FLIPUI_THEME=dark "$P" 258-row-action-withheld-caller-dark "231:600,139:900" 4
 "$P" 259-row-action-empty-thread "30:600,28:900" 4
 FLIPUI_THEME=dark "$P" 260-row-action-empty-thread-dark "30:600,28:900" 4
fi

if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-toast-"* ]]; then
 "$R/tools/build-ui-fixture.sh" "$R/tests/ui_toast_scope_device.c" "$work/toast-preview" apps shell
 toast_settings="$work/toast-settings"
 mkdir "$toast_settings"
 for setting in call_sound call_vibration alert_vibration; do printf '0\n' > "$toast_settings/$setting"; done
 (
  export FLIP_UI_PREVIEW_BINARY="$work/toast-preview" FLIP_SETTINGS_DIR="$toast_settings"
  export FLIP_UI_PREVIEW_EVERY_SHARD=1   # its fixture binary saves fixtures that later captures read: every shard runs these
  FLIP_TOAST_PREVIEW=call "$P" 265-toast-incoming-call "" 5
  FLIPUI_THEME=dark FLIP_TOAST_PREVIEW=call "$P" 266-toast-incoming-call-dark "" 5
  FLIP_TOAST_PREVIEW=after-call "$P" 267-toast-save-after-call "" 6
  FLIPUI_THEME=dark FLIP_TOAST_PREVIEW=after-call "$P" 268-toast-save-after-call-dark "" 6
  FLIP_TOAST_PREVIEW=alert "$P" 269-toast-live-alert "" 5
  FLIPUI_THEME=dark FLIP_TOAST_PREVIEW=alert "$P" 270-toast-live-alert-dark "" 5
  FLIP_TOAST_PREVIEW=after-alert "$P" 271-toast-save-after-alert "" 6
  FLIPUI_THEME=dark FLIP_TOAST_PREVIEW=after-alert "$P" 272-toast-save-after-alert-dark "" 6
 )
fi

# Clock (alarms). Two plain routes start with no alarms (also crawled by tools/ux/journeys/harness.py); the rest use
# a synthetic store (tools/ux/clock-alarm/clock_fixture.py: Wednesday 2026-11-18 06:20, New York) and pin the
# alarms' clock with FLIPUI_ALARM_CLOCK, so the list, the default time, the toasts and the ringing never depend on
# the host's clock.
"$P" 400-clock-empty "28,10,28" 3
FLIPUI_THEME=dark "$P" 401-clock-empty-dark "28,10,28" 3
"$P" 412-clock-settings "28,10,28:900,139" 3
FLIPUI_THEME=dark "$P" 413-clock-settings-dark "28,10,28:900,139" 3
clock_at() { TZ=America/New_York python3 -c 'import sys,time;from datetime import datetime;print(int(time.mktime(datetime.strptime(sys.argv[1],"%Y-%m-%d %H:%M:%S").timetuple())))' "$1"; }
# Every capture starts from the same store: a run that ends while an alarm rings leaves it ringing in the store.
clock_store() { rm -rf "$work/clock-seed"; TZ=America/New_York python3 "$R/tools/ux/clock-alarm/clock_fixture.py" "$work/clock-seed" "2026-11-18 06:20" "$@" >/dev/null; }
clock_preview() { local at=$1; shift; rm -rf "$work/clock"; cp -r "$work/clock-seed" "$work/clock"
 FLIP_UI_PREVIEW_SCRATCH="$work/clock" TZ=America/New_York FLIP_SETTINGS_DIR="$work/clock" FLIPUI_ALARM_CLOCK="0:$(clock_at "$at")" "$P" "$@"; }
clock_both() { clock_preview "$1" "$2-$3" "$4" "$5"; FLIPUI_THEME=dark clock_preview "$1" "$(($2 + 1))-$3-dark" "$4" "$5"; }
clock_store --empty
clock_both "2026-11-18 06:20:00" 402 clock-new "28,10,28:900,28" 4
clock_both "2026-11-18 06:20:00" 404 clock-set-time "28,10,28:900,28:900,28:900,106" 5
clock_both "2026-11-18 06:20:00" 406 clock-repeat "28,10,28:900,28:900,108,28:900,108,28" 6
clock_both "2026-11-18 06:20:00" 408 clock-sound "28,10,28:900,28:900,108,108,28:900" 5
clock_both "2026-11-18 06:20:00" 410 clock-label "28,10,28:900,28:900,108,108,108,108,28:900,5:300,10:300,7:600" 8
clock_store
clock_both "2026-11-18 06:20:00" 414 clock-list "28,10,28" 4
clock_both "2026-11-18 06:20:00" 416 clock-options "28,10,28:900,139" 5
clock_both "2026-11-18 06:20:00" 418 clock-edit "28,10,28:900,139:900,108,28" 6
clock_both "2026-11-18 06:20:00" 420 clock-delete "28,10,28:900,139:900,108,108,28" 6
clock_both "2026-11-18 06:29:52" 422 clock-ringing "" 12
clock_both "2026-11-18 06:29:52" 424 clock-ringing-outer "252=1" 12
clock_both "2026-11-18 06:29:52" 426 clock-silenced "0:11000,48" 13
clock_both "2026-11-18 06:29:52" 428 clock-snoozed "0:11000,28:1500,28,10,28" 16
# a label longer than the screen: under the time, wrapped at the page's width (it ran off both edges until 2026-11-21)
# Clock's Timer and Stopwatch tabs (tools/ux/clock-timer): their stores seeded (synthetic) with this host's boot and the
# boot clock pinned at 1,000 s (FLIPUI_TIMER_CLOCK), so a running timer or stopwatch shows the same time in every run.
timer_preview() { local name=$1 keys=$2 wait=$3 boot; boot=$(cat /proc/sys/kernel/random/boot_id)
 rm -rf "$work/timer"; mkdir -p "$work/timer"
 if [ -n "${4:-}" ]; then printf '%s\n' "${4//BOOT/$boot}" > "$work/timer/timer"; fi
 if [ -n "${5:-}" ]; then printf '%s\n' "${5//BOOT/$boot}" > "$work/timer/stopwatch"; fi
 FLIP_UI_PREVIEW_SCRATCH="$work/timer" FLIP_SETTINGS_DIR="$work/timer" FLIPUI_TIMER_CLOCK=1000000 "$P" "$name" "$keys" "$wait"; }
timer_both() { timer_preview "$1-$2" "$3" "$4" "${5:-}" "${6:-}"; FLIPUI_THEME=dark timer_preview "$(($1 + 1))-$2-dark" "$3" "$4" "${5:-}" "${6:-}"; }
timer_both 440 clock-timer "28,10,28:900,106" 4
timer_both 442 clock-timer-typed "28,10,28:900,106:600,6,11,11" 5
timer_both 444 clock-timer-running "28,10,28:900,106" 4 "timer 1 1 300000 300000 952000 1795000000000 BOOT"
timer_both 446 clock-timer-paused "28,10,28:900,106" 4 "timer 1 2 300000 252000 0 0 -"
timer_both 448 clock-timer-ringing "" 6 "timer 1 1 300000 300000 600000 1795000000000 BOOT"
timer_both 452 clock-stopwatch "28,10,28:900,106:600,106" 5
timer_both 454 clock-stopwatch-running "28,10,28:900,106:600,106" 5 "" "stopwatch 1 1 0 916600 1795000000000 BOOT 2 30500,61200"
timer_both 456 clock-stopwatch-paused "28,10,28:900,106:600,106" 5 "" "stopwatch 1 2 83400 0 0 - 2 30500,61200"
timer_both 458 clock-timer-settings "28,10,28:900,106:600,139:900,108,108,108,108" 6
sed -i 's/\tWork$/\tPick up the children from school and then go to the dentist/' "$work/clock-seed/alarms"
clock_both "2026-11-18 06:29:52" 922 clock-ringing-long-label "" 12
clock_store --missed
clock_preview "2026-11-18 06:20:00" 430-clock-missed "139" 4
FLIPUI_THEME=dark clock_preview "2026-11-18 06:20:00" 431-clock-missed-dark "139" 4
printf 'garbage\n' > "$work/clock-seed/alarms"
clock_preview "2026-11-18 06:20:00" 432-clock-unavailable "28,10,28" 4
FLIPUI_THEME=dark clock_preview "2026-11-18 06:20:00" 433-clock-unavailable-dark "28,10,28" 4
rm -rf "$work/clock" "$work/clock-seed"
# Music and Radio (tools/ux/music/captures.sh: its own synthetic library fixtures, Menu tiles 10 and 14). m01-m58 and r01-r26, light and dark.
music_names=$(tr ',' '\n' <<< "${FLIP_UI_PREVIEW_SCREENS:-}" | grep '^[mr][0-9]' | tr '\n' ' ' || true)
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [ -n "$music_names" ]; then
    FLIP_UI_PREVIEW_SCREENS= "$R/tools/ux/music/captures.sh" "$R" "$R/docs/ui" $music_names >/dev/null
fi
# Bluetooth PIN/passkey pairing prompts (tools/platform/bt-pairing-agent/ui fixture, one scene each). 600-615.
bt_scenes="confirm passkey passkey-empty pin display authorize busy rejected"
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-bt-pair-"* ]]; then
    "$R/tools/build-ui-fixture.sh" "$R/tools/platform/bt-pairing-agent/ui/ui_bt_pairing_fixture.c" "$work/bt-pair" apps shell >/dev/null
    n=600
    for scene in $bt_scenes; do
        FLIP_BT_PAIR_PREVIEW=$scene FLIP_UI_PREVIEW_BINARY="$work/bt-pair" "$P" "$n-bt-pair-$scene" "" 3
        FLIP_BT_PAIR_PREVIEW=$scene FLIPUI_THEME=dark FLIP_UI_PREVIEW_BINARY="$work/bt-pair" "$P" "$((n+1))-bt-pair-$scene-dark" "" 3
        n=$((n+2))
    done
fi
# A file over Bluetooth (tools/platform/bt-receive; sender.py in place of flip-bt-receive). 1054-1065.
bt_receive() { # NAME KEYS SECONDS MESSAGE...
    local name=$1 keys=$2 seconds=$3 sender; shift 3
    if [ -n "${FLIP_UI_PREVIEW_SCREENS:-}" ] && [[ ",$FLIP_UI_PREVIEW_SCREENS," != *",$name,"* ]]; then return 0; fi
    python3 -I "$R/tools/platform/bt-receive/ui/sender.py" "$work/bt-receive" "$@" >/dev/null 2>&1 & sender=$!
    FLIP_UI_PREVIEW_SCRATCH="$work/bt-receive" FLIPUI_BT_RECEIVE_SOCK="$work/bt-receive" "$P" "$name" "$keys" "$seconds"
    kill "$sender" 2>/dev/null || true; wait "$sender" 2>/dev/null || true
    rm -f "$work/bt-receive"
}
bt_file="ask|2202009|Alex's phone|Lake.jpg" n=1054 sent=1082
for theme in light dark; do
    suffix=; [ "$theme" = light ] || suffix=-dark
    export FLIPUI_THEME=$theme
    bt_receive "$n-bt-receive-notice$suffix" "0:2200" 5 "$bt_file"
    bt_receive "$((n+1))-bt-receive-question$suffix" "0:2200,28:400" 5 "$bt_file"
    bt_receive "$((n+2))-bt-receive-progress$suffix" "0:2200,28:400,28:600,139:600" 6 "$bt_file" "got|925000"
    bt_receive "$((n+3))-bt-receive-stop$suffix" "0:2200,28:400,28:600,139:600,28:400" 6 "$bt_file" "got|925000"
    bt_receive "$((n+4))-bt-receive-saved$suffix" "0:2200,28:400,28:600" 5 "$bt_file" "saved|/nowhere/Lake.jpg"
    bt_receive "$((n+5))-bt-receive-closed$suffix" "252=1" 5 "$bt_file"
    bt_receive "$sent-bt-send-progress$suffix" "0:2200,139:600" 5 "send|2202009|Lake.jpg" "got|925000"
    bt_receive "$((sent+1))-bt-send-stop$suffix" "0:2200,139:600,28:400" 5 "send|2202009|Lake.jpg" "got|925000"
    bt_receive "$((sent+2))-bt-send-sent$suffix" "0:2200" 4 "send|2202009|Lake.jpg" "got|925000" "sent|1"
    bt_receive "$((sent+3))-bt-send-failed$suffix" "0:2200" 4 "send|2202009|Lake.jpg" "failed"
    n=$((n+6)) sent=$((sent+4))
done
unset FLIPUI_THEME
# A call on a Bluetooth headset (tools/platform/bt-audio; headset.py in place of flip-hfp): the call, where it is heard, the
# headset's volume, and its battery in the list of devices. 1317-1324.
bt_headset() { # NAME KEYS SECONDS
    local name=$1 keys=$2 seconds=$3 headset producer
    if [ -n "${FLIP_UI_PREVIEW_SCREENS:-}" ] && [[ ",$FLIP_UI_PREVIEW_SCREENS," != *",$name,"* ]]; then return 0; fi
    rm -rf "$work/bt-headset"; mkdir -p "$work/bt-headset/settings"
    python3 -I "$R/tools/platform/bt-audio/ui/headset.py" "$work/bt-headset/socket" >/dev/null 2>&1 & headset=$!
    (sleep 2; calls_now 1:0) & producer=$!
    FLIP_SETTINGS_DIR="$work/bt-headset/settings" FLIPUI_CALLS="$work/calls" FLIP_UI_PREVIEW_SCRATCH="$work/bt-headset" FLIPUI_BT_HANDSFREE_SOCK="$work/bt-headset/socket" "$P" "$name" "$keys" "$seconds"
    wait "$producer"; kill "$headset" 2>/dev/null || true; wait "$headset" 2>/dev/null || true
    rm -rf "$work/bt-headset"; : > "$work/events"
}
n=1317
for theme in light dark; do
    suffix=; [ "$theme" = light ] || suffix=-dark
    export FLIPUI_THEME=$theme
    bt_headset "$n-bt-call$suffix" "" 4
    bt_headset "$((n+1))-bt-call-audio$suffix" "0:2800,28:400" 5
    bt_headset "$((n+2))-bt-call-audio-phone$suffix" "0:2800,28:400,28:600,28:400" 6
    bt_headset "$((n+3))-bt-call-volume$suffix" "0:2800,115:400" 5
    n=$((n+4))
done
unset FLIPUI_THEME
# Airplane mode (tools/platform/flight-mode): the switch, the status bar, the callback-mode question, refused dial.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-airplane"* ]]; then
 airplane="$work/airplane"; mkdir -p "$airplane/settings" "$airplane/device" "$airplane/mock"
 cp -a "$work/mock/." "$airplane/mock/"
 printf '{"candidate":false,"category":0,"routing":0,"radio_count":1,"property_count":0,"connected":1,"admission":1}\nOK\n' > "$airplane/mock/flip-modemd"
 printf '%s 1 0 -1 99 0\n' "$radio_pid" > "$airplane/radio-off.status"          # RF off: no registration
 (
  export FLIP_SETTINGS_DIR="$airplane/settings" FLIPUI_MOCK="$airplane/mock" FLIP_DEVICE_DIR="$airplane/device"
  registered=$FLIPUI_MODEM_STATUS
  export FLIPUI_MODEM_STATUS="$airplane/radio-off.status"           # as the radio reports once RF is off
  rm -f "$airplane/settings/flight_mode"
  FLIP_UI_PREVIEW_EVERY_SHARD=1 "$P" 338-settings-network-airplane "28,7,28,28,28:600" 4
  rm -f "$airplane/settings/flight_mode"
  FLIP_UI_PREVIEW_EVERY_SHARD=1 FLIPUI_THEME=dark "$P" 339-settings-network-airplane-dark "28,7,28,28,28:600" 4   # 340-343 read its flight_mode
  "$P" 340-home-airplane "" 3
  FLIPUI_THEME=dark "$P" 341-settings-airplane-dark "28,7,28" 3
  "$P" 342-dial-airplane "3,3,3,231:300" 3
  FLIPUI_THEME=dark "$P" 343-dial-airplane-dark "3,3,3,231:300" 3
  # Wi-Fi calling registered in airplane mode: the VoWiFi handset beside the plane, its waves by the Wi-Fi link (-80 dBm: the dot only), no signal
  printf '1\n' > "$airplane/device/volte"; printf '1\n' > "$airplane/device/vowifi"
  FLIPUI_WIFI_RSSI=-80 "$P" 1144-home-vowifi-airplane "" 3
  FLIPUI_WIFI_RSSI=-80 FLIPUI_THEME=dark "$P" 1145-home-vowifi-airplane-dark "" 3
  rm -f "$airplane/device/volte" "$airplane/device/vowifi"
  export FLIPUI_MODEM_STATUS="$registered"
  rm -f "$airplane/settings/flight_mode"; printf '1\n' > "$airplane/device/ecbm"
  "$P" 344-airplane-callback-question "28,7,28,28,28:600" 4
  FLIPUI_THEME=dark "$P" 345-airplane-callback-question-dark "28,7,28,28,28:600" 4
 )
fi
# Hotspot (Settings > Network > Hotspot, tools/platform/hotspot): off and on, connected devices and both empty
# states, the two editors (Save hidden while the value is not valid), both choices, the open-network warning, the
# change confirmation while devices are connected, a refused start, the end for no internet, airplane mode, and
# the Network page while it is on. Synthetic status variants from ui-preview-fixtures.py. 700-731, light and dark.
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"hotspot"* ]]; then
 hotspot="$work/hotspot"; mkdir -p "$hotspot/mock" "$hotspot/settings" "$hotspot/airplane"
 cp -a "$work/mock/." "$hotspot/mock/"
 printf '1\n' > "$hotspot/airplane/flight_mode"
 printf '%s 1 0 -1 99 0\n' "$radio_pid" > "$hotspot/radio-off.status"          # airplane mode: RF off
 (
  # One shard renders the block in its serial order: 704/705 type into the editor as it opens, and rendered without
  # 702/703 just before them, one more Erase lands (a filtered serial run of 704 alone does the same).
  export FLIP_UI_PREVIEW_GROUP=hotspot
  export FLIPUI_MOCK="$hotspot/mock" FLIP_SETTINGS_DIR="$hotspot/settings"     # nothing of the host
  export FLIP_DEVICE_DIR="$hotspot/device"; mkdir -p "$FLIP_DEVICE_DIR"          # flip-hotspot's tether flag
  page="28,7,28,28,108,108,108,108,28"                    # Airplane mode, Wi-Fi, Wi-Fi networks, Mobile network, Hotspot
  shot() {   # shot NUMBER NAME KEYS [seconds]: light, then dark as NUMBER+1
   "$P" "$1-$2" "$3" "${4:-4}"
   FLIPUI_THEME=dark "$P" "$(($1 + 1))-$2-dark" "$3" "${4:-4}"
  }
  status() {   # status VARIANT: what flip-hotspot says; station Wi-Fi is off while the hotspot is on (stock)
   cp "$hotspot/mock/hotspot.$1" "$hotspot/mock/flip-hotspot.status"
   case $1 in on*) printf 'wpa_state=DISCONNECTED\n' ;; *) cat "$work/mock/wpa_cli" ;; esac > "$hotspot/mock/wpa_cli"
   case $1 in on*) printf '1\n' > "$FLIP_DEVICE_DIR/tether" ;; *) rm -f "$FLIP_DEVICE_DIR/tether" ;; esac
  }
  status off
  shot 700 hotspot-off "$page"
  shot 702 hotspot-name "$page,108,28"
  shot 704 hotspot-password-short "$page,108,108,28,48,48,48,48" 5
  shot 706 hotspot-security "$page,108,108,108,28"
  shot 708 hotspot-open-warning "$page,108,108,108,28,108,28" 5
  shot 710 hotspot-auto-off "$page,108,108,108,108,108,28" 5
  shot 712 hotspot-devices-off "$page,108,108,108,108,28"
  status on
  shot 714 hotspot-on "$page"
  shot 716 hotspot-devices "$page,108,108,108,108,28"
  shot 718 hotspot-save-confirm "$page,108,28,28"
  status on-empty
  shot 720 hotspot-devices-none "$page,108,108,108,108,28"
  status open
  shot 722 hotspot-open "$page"
  status refused
  shot 724 hotspot-refused "$page,28:900" 5
  status no-internet
  shot 726 hotspot-no-internet "$page"
  status off; printf 'wpa_state=DISCONNECTED\n' > "$hotspot/mock/wpa_cli"     # airplane mode paused Wi-Fi
  FLIP_SETTINGS_DIR="$hotspot/airplane" FLIPUI_MODEM_STATUS="$hotspot/radio-off.status" shot 728 hotspot-airplane "$page"
  cp "$hotspot/mock/settings-info.hotspot-on" "$hotspot/mock/flip-settings-info"
  status on-empty
  shot 730 settings-network-hotspot-on "28,7,28,28,108,108,108,108" 3
  # It turned itself off: the tether flag drops 1.5 s after start, the notice card on Home.
  ended() {   # ended NUMBER NAME VARIANT: light, then dark as NUMBER+1
   for n in 0 1; do
    status "$3"; printf '1\n' > "$FLIP_DEVICE_DIR/tether"; (sleep 1.5; rm -f "$FLIP_DEVICE_DIR/tether") &
    dropped="$FLIP_DEVICE_DIR/tether"                                # by the line above, while the capture runs
    if [ $n = 0 ]; then FLIP_UI_PREVIEW_SCRATCH=$dropped "$P" "$1-$2" "" 5; else FLIP_UI_PREVIEW_SCRATCH=$dropped FLIPUI_THEME=dark "$P" "$(($1 + 1))-$2-dark" "" 5; fi
    wait
   done
  }
  ended 732 hotspot-ended-idle idle
  ended 734 hotspot-ended-no-internet no-internet
 )
fi
# Mobile network (tools/telephony/mobile-data): the Mobile data and Roaming switches flip-mobiled reads,
# Mobile data off, the question before roaming is allowed, roaming allowed, a line without data (Mobile network page
# and the hotspot's refusal). 800-811, light and dark; each run
# starts from the defaults (Mobile data on, Roaming off) in its own settings directory (nothing of the host's).
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"mobile-"* ]]; then
 mobile="$work/mobile-settings"; mkdir -p "$mobile"
 (
  export FLIP_SETTINGS_DIR="$mobile"
  page="28,7,28,28,108,108,108,28"                        # Settings, Network, Mobile network (fourth row)
  shot() {   # shot NUMBER NAME KEYS: light, then dark as NUMBER+1
   # PREF: the older calling preference on a phone that has it (flip_calling.h: 0 Automatic ... 3 Wi-Fi calling only)
   rm -f "$mobile"/*; [ -z "${PREF:-}" ] || printf '%s\n' "$PREF" > "$mobile/calling_preference"
   FLIP_UI_PREVIEW_SCRATCH=$mobile "$P" "$1-$2" "$3" 5
   rm -f "$mobile"/*; [ -z "${PREF:-}" ] || printf '%s\n' "$PREF" > "$mobile/calling_preference"
   FLIP_UI_PREVIEW_SCRATCH=$mobile FLIPUI_THEME=dark "$P" "$(($1 + 1))-$2-dark" "$3" 5
  }
  shot 800 mobile-network "$page"
  # Down at the last switch scrolls on to the facts below the page (IMS and MMS APN); nothing is offered for the
  # switch that is out of view (the centre key is empty)
  shot 920 mobile-network-end "$page,108,108:400,108:400,108:900"
  shot 802 mobile-data-off "$page,28"
  shot 804 mobile-roaming-question "$page,108,28:600"
  shot 806 mobile-roaming-on "$page,108,28:600,139:600"
  # HD Calling, only where the radio side publishes the IMS registration (/run/flip-device/volte), with its status under
  # the title: on, off, connecting (the wait after a radio start), switching (a handover), a problem (the modem refused)
  for d in on off connecting switching problem; do mkdir -p "$work/mobile-calling/$d"; printf '0\n' > "$work/mobile-calling/$d/volte"; done
  printf '1\n' | tee "$work/mobile-calling/on/volte" "$work/mobile-calling/switching/volte" "$work/mobile-calling/problem/volte-problem" >/dev/null
  printf '999999999\n' | tee "$work/mobile-calling/connecting/volte-activating" "$work/mobile-calling/switching/calling-handover" >/dev/null
  hd="28,7,28,108,108,28"                                  # Settings, Calls: its first row
  FLIP_DEVICE_DIR="$work/mobile-calling/on" shot 1100 calls-hd-calling-on "$hd"
  FLIP_DEVICE_DIR="$work/mobile-calling/off" shot 1098 calls-hd-calling-off "$hd,28:600,28:300,48:600"
  FLIP_DEVICE_DIR="$work/mobile-calling/connecting" shot 1104 calls-hd-calling-connecting "$hd"
  FLIP_DEVICE_DIR="$work/mobile-calling/switching" shot 1108 calls-hd-calling-switching "$hd"
  FLIP_DEVICE_DIR="$work/mobile-calling/problem" shot 1106 calls-hd-calling-problem "$hd"
  # Its page: Automatic Connection on (Connection Preference greyed) and off, and the two lists
  export FLIP_DEVICE_DIR="$work/mobile-calling/on"
  PREF=0 shot 1110 calls-hd-calling-automatic "$hd,28:600"
  PREF=0 shot 1112 calls-hd-calling-roaming-list "$hd,28:600,108:300,28:600"
  shot 1114 calls-hd-calling-preference "$hd,28:600,108:300,108:300,108:600"
  shot 1116 calls-hd-calling-preference-list "$hd,28:600,108:300,108:300,108:300,28:600"
  unset FLIP_DEVICE_DIR
  # the network answered ESM #33 (the line has no data): said under the switch, and by the hotspot's switch
  printf 'no-plan\n' > "$work/mobile-report"
  FLIP_MOBILE_REPORT="$work/mobile-report" shot 808 mobile-data-no-plan "$page"
  mkdir -p "$work/mobile-hotspot"; cp -a "$work/mock/." "$work/mobile-hotspot/"
  sed 's/^reason\t-$/reason\tno-plan/' "$work/mock/flip-hotspot.status" > "$work/mobile-hotspot/flip-hotspot.status"
  FLIPUI_MOCK="$work/mobile-hotspot" shot 810 hotspot-no-plan "28,7,28,28,108,108,108,108,28"
 )
fi

# Silent and Vibrate (docs/ui/sound-profile.md): the Volume page in each mode and the volume key's toast,
# with stock's status-bar mark. Each capture has its own settings folder (the key changes the stored mode).
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-ringer-"* ]]; then
 (
  ringer() {   # ringer NUMBER NAME STORED-MODE KEYS SECONDS: light, then dark as NUMBER+1; the volume at its lowest level
   local theme name
   for theme in light dark; do
    name="$1-$2"; [ $theme = light ] || name="$(($1 + 1))-$2-dark"
    rm -rf "$work/ringer"; mkdir -p "$work/ringer"; printf '0\n' > "$work/ringer/volume"
    [ -z "$3" ] || printf '%s\n' "$3" > "$work/ringer/ringer_mode"
    FLIP_UI_PREVIEW_SCRATCH="$work/ringer" FLIPUI_THEME=$theme FLIP_SETTINGS_DIR="$work/ringer" "$P" "$name" "$4" "$5"
   done
  }
  ringer 888 ringer-sound-vibrate 1 "28,7,28,108,108,108,28,28" 4      # Settings, Sound & vibration, Volume
  ringer 890 ringer-sound-silent 0 "28,7,28,108,108,108,28,28" 4
  ringer 898 ringer-settings-vibrate 1 "28,7,28,108,108,108,28" 4       # the Volume row says the mode
  ringer 892 ringer-key-vibrate "" "0:1600,114" 3
  ringer 894 ringer-key-silent 1 "0:1600,114" 3
  outer_ringer() {   # the closed lid with nothing pending: the outer clock says the mode
   mock_value flip-message.unread-count $'0\n'; mock_value flip-call-log.count $'0\n'
   mock_value flip-call-log.missed-newest $'0\t\t0\t\n'; mock_value flip-message.notifications-ui ''
   ringer 1052 outer-ringer-vibrate 1 "252=1" 3
  }
  isolated_mock outer_ringer
 )
fi

# The Terminal (build/gui/terminal.c, docs/ui/terminal.md): a synthetic shell (no host data); the Menu's fourth tile.
# Medium (the default), Small and Large; Options; Keys; Close terminal asked; two terminals.
(
 export FLIP_TERMINAL_COMMAND='printf "media# ls\nMusic  Note  Pictures  Recordings\nmedia# uname -m\narmv7l\nmedia# "; sleep 60'
 T="28:900,5:300,28:2500"
 "$P" 960-terminal "$T" 5
 mkdir -p "$work/term-small" "$work/term-large"; printf '0\n' > "$work/term-small/terminal_text_size"; printf '2\n' > "$work/term-large/terminal_text_size"
 FLIP_SETTINGS_DIR="$work/term-small" "$P" 961-terminal-small "$T" 8
 FLIP_SETTINGS_DIR="$work/term-large" "$P" 962-terminal-large "$T" 5
 "$P" 963-terminal-options "$T,139:1200" 6
 "$P" 964-terminal-keys "$T,139:1200,28:1200" 7
 "$P" 965-terminal-close "$T,139:1200,108,108,28:1200" 7
 "$P" 966-terminal-second "$T,139:1200,108,28:2500" 8
 "$P" 967-terminal-two-options "$T,139:1200,108,28:2500,139:1200" 9
 FLIPUI_THEME=dark "$P" 974-terminal-dark "$T" 5
 FLIPUI_THEME=dark "$P" 975-terminal-options-dark "$T,139:1200" 6
 FLIPUI_THEME=dark "$P" 976-terminal-keys-dark "$T,139:1200,28:1200" 7
 FLIPUI_THEME=dark "$P" 977-terminal-close-dark "$T,139:1200,108,108,28:1200" 7
 "$P" 970-terminal-symbols "$T,522:1500" 6
 FLIPUI_THEME=dark "$P" 971-terminal-symbols-dark "$T,522:1500" 6
)
# Symbols (stock's table) from a message's text field: * opens it; the second page (* again)
"$P" 972-field-symbols "30:400,139:400,28:900,108:500,522:1500" 5
"$P" 973-field-symbols-page "30:400,139:400,28:900,108:500,522:1500,522:800" 5
FLIPUI_THEME=dark "$P" 979-field-symbols-dark "30:400,139:400,28:900,108:500,522:1500" 5
# The recovery console (build/flipterm), run by flip-session when the GUI cannot: its own renderer
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"recovery-console"* ]]; then
    python3 "$R/tools/ui-terminal-previews.py" "${FLIP_UI_PREVIEW_SCREENS:-}" >/dev/null || echo "recovery console capture" >> "$FLIP_UI_PREVIEW_FAILURES"
fi

# Actual-GUI synthetic suites share one compiler/renderer and grouped publication map.
# Outcomes980-995 and1002-1005; authoritative unread996-1001. No real store or phone operations.
for store_suite in outcomes unread; do
    store_prefix=store; [ "$store_suite" != unread ] || store_prefix=unread
if [ -z "${FLIP_UI_PREVIEW_SCREENS:-}" ] || [[ ",$FLIP_UI_PREVIEW_SCREENS," == *"-$store_prefix-"* ]]; then
    # One grouped fixture owns the complete light/dark inventory. Every shard records every name, but only
    # the group's owner renders; its private output directory is the only publication destination.
    store_names=$(python3 "$R/tools/ui-store-outcomes.py" --suite "$store_suite" --names)
    store_owned=
    while IFS= read -r name; do
        decision=0
        FLIP_UI_PREVIEW_GROUP="store-$store_suite" "$R/tools/ui-preview-owner.sh" "$name" || decision=$?
        case $decision in
            0) store_owned=1 ;;
            3) ;;
            *) echo "store outcome capture: no shard decision for $name" >&2; exit 1 ;;
        esac
    done <<< "$store_names"
    if [ -n "$store_owned" ]; then
        if ! python3 "$R/tools/ui-store-outcomes.py" --suite "$store_suite" --docs "$out" --receipt "$work/store-$store_suite-captures.json"; then
            while IFS= read -r name; do echo "${name%.png}: $store_suite fixture failed"; done <<< "$store_names" >> "$FLIP_UI_PREVIEW_FAILURES"
        fi
    fi
fi
done

# The end: only now is the set of captures whole. A capture whose render failed kept its old picture; say which.
finished=1
if [ -n "${FLIP_UI_PREVIEW_RECEIPT:-}" ]; then          # the shard's end, for tools/ui-previews-parallel.sh
	if [ -s "$FLIP_UI_PREVIEW_FAILURES" ]; then sed 's/^/failed /' "$FLIP_UI_PREVIEW_FAILURES"; else echo complete; fi > "$FLIP_UI_PREVIEW_RECEIPT"
fi
if [ -s "$FLIP_UI_PREVIEW_FAILURES" ]; then
	echo "CAPTURES FAILED (their old pictures are kept):" >&2
	sed 's/^/  /' "$FLIP_UI_PREVIEW_FAILURES" >&2
	exit 1
fi
