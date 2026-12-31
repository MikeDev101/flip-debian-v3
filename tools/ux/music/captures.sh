#!/bin/bash
# Music captures, synthetic data only (fixtures.py), real ARM/LVGL rendering under qemu-arm.
#   tools/ux/music/captures.sh TREE OUT [NAME ...]
# TREE: a source tree whose build/gui/flip-ui is built (the private prototype tree, or the repository once
# integrated). Each capture starts from a fresh Music state; PNGs go to OUT (main and outer display side by side).
set -euo pipefail
TREE=$(cd "$1" && pwd); OUT=$(mkdir -p "$2" && cd "$2" && pwd); shift 2
HERE=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/music-captures-XXXXXX")
trap 'rm -rf "$work"' EXIT
python3 "$TREE/tools/ui-preview-fixtures.py" "$work" >/dev/null
cp "$work/mock/flip-message.notifications-ui" "$work/notifications.saved"
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts"
export FLIPUI_EVENTS="$work/events" FLIP_T9_DICT="$TREE/build/rootfs-overlay/usr/share/flip/t9-en.tsv"
export FLIP_MEDIA_CACHE="$work/cache" FLIPUI_GALLERY_TOKEN=99999999999999999999999999999999   # the shared thumbnail cache
wanted=" $* "
shot() {   # NAME KEYS SECONDS [fixture options] ; FLIPUI_THEME from the caller
    local name=$1 keys=$2 seconds=$3; shift 3
    [ "$wanted" = "  " ] || [[ "$wanted" == *" $name "* ]] || return 0
    rm -rf "$work/mock/music-state" "$work/files/Music"
    python3 "$HERE/fixtures.py" "$work/mock" "$work/files" "$@"
    # the player's state, its plays and the playlists are made afresh above for every shot: not carried state
    FLIP_UI_PREVIEW_SCRATCH="$work/mock/music-state $work/mock/music-plays $work/files/Music ${FLIP_UI_PREVIEW_SCRATCH_MORE:-}" \
        "$TREE/tools/ui-preview.sh" "$name" "$keys" "$seconds" >/dev/null
    [ "$TREE/docs/ui" -ef "$OUT" ] || mv "$TREE/docs/ui/$name.png" "$OUT/$name.png"
    echo "$OUT/$name.png"
}
MENU="28:600"; MUSIC="$MENU,105:400,2,28:700"; SONGS="$MUSIC,28:800"; NOW="$SONGS,108,28:1200"
shot m01-menu "$MENU,105:400,2" 3
shot m02-music "$MUSIC" 3
shot m03-songs "$SONGS" 4
shot m04-songs-search "$SONGS,5,6:900" 5
shot m05-artists "$MUSIC,108,28:800" 4
shot m06-albums "$MUSIC,108,108,28:800" 4
shot m07-album "$MUSIC,108,108,28:800,108,28:800" 5
shot m08-folders "$MUSIC,108,108,108,108,28:800" 4
shot m09-now-playing "$NOW" 5
shot m10-now-paused "$NOW,28:700" 6
shot m11-now-options "$NOW,139:800" 6
shot m12-play-mode "$NOW,139:800,108,28:800" 7
shot m13-play-mode-shuffle "$NOW,139:800,108,28:800,103,103,28:900" 11
shot m14-details "$NOW,139:800,108,108,108,108,28:800" 9
shot m14-details-end "$NOW,139:800,108,108,108,108,28:800,108:300,108:300,108:300,108:600" 11
shot m15-delete "$NOW,139:800,108,108,108,108,108,28:800" 9
shot m16-next "$NOW,106:1000" 6
shot m17-seek-held "$NOW,106=1:2600" 7
shot m18-music-now-row "$NOW,158:600,158:800" 8
shot m19-home-playing "$NOW,116=1:60,116=0:900" 6
: > "$work/mock/flip-message.notifications-ui"
cp "$work/mock/flip-call-log.missed-newest" "$work/missed.saved"; printf '0\t\t0\t\n' > "$work/mock/flip-call-log.missed-newest"
shot m20-lid-closed "$NOW,252=1:1500" 6                                    # the outer display has one look in both appearances
volume_shot() {   # NAME KEY STORED: a volume key with the lid closed; the settings are made afresh
    mkdir -p "$work/volume"; rm -f "$work/volume"/*; echo "$3" > "$work/volume/volume"
    FLIP_SETTINGS_DIR="$work/volume" FLIP_UI_PREVIEW_SCRATCH_MORE="$work/volume" shot "$1" "$NOW,252=1:1500,$2:700" 7
}
volume_shot m60-lid-closed-volume 114 60
volume_shot m61-lid-closed-volume-off 115 7
cp "$work/missed.saved" "$work/mock/flip-call-log.missed-newest"              # with a missed call: a mark beside the picture
shot m21-lid-closed-paused "$NOW,252=1:800,183:700" 7
shot m58-lid-closed-no-picture "$SONGS,108,108,108,28:1200,252=1:1500" 11
cp "$work/notifications.saved" "$work/mock/flip-message.notifications-ui"
shot m22-songs-empty "$SONGS" 4 --empty
shot m23-long-list-more "$SONGS,108=1:3500,108=0:600" 8 --rows 60
FLIPUI_THEME=dark shot m24-music-dark "$MUSIC" 3
FLIPUI_THEME=dark shot m25-songs-dark "$SONGS" 4
FLIPUI_THEME=dark shot m26-artists-dark "$MUSIC,108,28:800" 4
FLIPUI_THEME=dark shot m27-now-playing-dark "$NOW" 5
FLIPUI_THEME=dark shot m28-now-paused-dark "$NOW,28:700" 6
FLIPUI_THEME=dark shot m29-now-options-dark "$NOW,139:800" 6
FLIPUI_THEME=dark shot m30-details-dark "$NOW,139:800,108,108,108,108,28:800" 9
FLIPUI_THEME=dark shot m31-songs-empty-dark "$SONGS" 4 --empty
FLIPUI_THEME=dark shot m32-music-now-row-dark "$NOW,158:600,158:800" 8
FLIPUI_THEME=dark shot m33-play-mode-dark "$NOW,139:800,108,28:800" 9
# Album pictures, playlists, Add to playlist (2026-11-18): synthetic pictures for three albums, two playlists.
PLAYLISTS="$MUSIC,108,108,108,28:800"; ROAD="$PLAYLISTS,108,108,108,108,108,28:800"; ADD="$SONGS,108,139:800,28:800"
shot m37-playlists "$PLAYLISTS" 11
FLIPUI_THEME=dark shot m38-playlists-dark "$PLAYLISTS" 11
shot m39-playlist "$ROAD" 11
FLIPUI_THEME=dark shot m40-playlist-dark "$ROAD" 11
shot m41-playlist-song-options "$ROAD,139:800" 11
shot m42-add-to-playlist "$ADD" 11
FLIPUI_THEME=dark shot m43-add-to-playlist-dark "$ADD" 11
shot m44-new-playlist "$ADD,28:800" 11
FLIPUI_THEME=dark shot m45-new-playlist-dark "$ADD,28:800" 11
shot m46-playlist-options "$PLAYLISTS,108,108,108,108,108,139:800" 11
shot m47-delete-playlist "$PLAYLISTS,108,108,108,108,108,139:800,108,108,108,28:800" 11
shot m48-most-played "$PLAYLISTS,108,108,28:800" 11
shot m49-recently-added "$PLAYLISTS,108,28:800" 11
shot m50-playlist-empty "$PLAYLISTS,108,108,108,108,28:800" 11
shot m51-album-options "$MUSIC,108,108,28:800,139:800" 11
shot m52-now-playing-no-picture "$SONGS,108,108,108,28:1200" 11
FLIPUI_THEME=dark shot m53-now-playing-no-picture-dark "$SONGS,108,108,108,28:1200" 11
FLIPUI_THEME=dark shot m54-albums-dark "$MUSIC,108,108,28:800" 11
shot m55-added-to-playlist "$ADD,108,108,28:400" 8
shot m56-playlist-unavailable "$PLAYLISTS,108,108,108,108,28:800" 11 --lost-playlist
FLIPUI_THEME=dark shot m57-playlist-song-options-dark "$ROAD,139:800" 11
# The library before the first index exists ("Loading": every mocked command answers 5 s late) and when it
# cannot be built ("Music unavailable": no published file, the index job says nothing).
rm -f "$work/mock/music-library.tsv"
FLIPUI_MOCK_DELAY_MS=5000 shot m34-songs-loading "$SONGS" 4 --empty-no-index
shot m35-songs-unavailable "$SONGS" 4 --empty-no-index
FLIPUI_THEME=dark shot m36-songs-unavailable-dark "$SONGS" 4 --empty-no-index

# Radio (docs/ui/radio.md): the same player with synthetic stations; the menu has it on a phone with flip-ffmpeg-live.
touch "$work/mock/flip-ffmpeg-live"
: > "$work/mock/flip-message.notifications-ui"; printf '0\t\t0\t\n' > "$work/mock/flip-call-log.missed-newest"
RADIO="$MENU,105:400,6,28:700"; MINE="$RADIO,28:800"; POPULAR="$RADIO,108,28:800"; ON="$MINE,28:1200"
found='http://one.example/live\tHarbor FM\tFrance, 128 kbps\nhttp://two.example/live\tRadio Café Zürich, a station with a long name\tSwitzerland, 192 kbps\nhttp://three.example/live\tNight Signal\tCanada\n'
radio() {   # NAME KEYS SECONDS [saved stations [directory answer [what the station says]]], each capture from fresh files
    rm -f "$work/mock/stations"; [ -z "${4:-}" ] || printf "$4" > "$work/mock/stations"
    printf "${5:-$found}" > "$work/mock/flip-stations.popular"; cp "$work/mock/flip-stations.popular" "$work/mock/flip-stations.search"
    printf "${6:-STATION Harbor FM\nTITLE Test Artist - A synthetic title that needs two lines\n}" > "$work/mock/flip-music.live"
    FLIP_UI_PREVIEW_SCRATCH_MORE="$work/mock/stations $work/mock/flip-stations.popular $work/mock/flip-stations.search $work/mock/flip-music.live" shot "$1" "$2" "$3"
}
for theme in light dark; do
    export FLIPUI_THEME=$theme; end=; n=0; [ $theme = light ] || { end=-dark; n=13; }
    r() { n=$((n + 1)); local name=$1; shift; radio "$(printf 'r%02d-%s%s' $n "$name" "$end")" "$@"; }
    r menu "$MENU,105:400,6" 3
    r radio "$RADIO" 4
    r my-stations "$MINE" 4
    r popular "$POPULAR" 4
    r now-playing "$ON" 6
    r station-options "$ON,139:800" 6
    r radio-now-row "$ON,158:600,158:800" 7
    r find "$RADIO,108,108,28:800" 5
    r add "$RADIO,108,108,108,28:800" 5
    r no-stations "$MINE" 4 '\n'
    r unavailable "$POPULAR" 4 "" '#exit 1\n'
    r station-unavailable "$ON" 5 "" "" '#exit 3\n'
    r lid-closed "$ON,252=1:1500" 8
done
unset FLIPUI_THEME
