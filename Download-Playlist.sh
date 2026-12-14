#!/bin/bash
# Download-Playlist.sh - Tak Playlist Downloader (Linux / macOS)
# Requires tak-common.sh in the same folder.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "$SCRIPT_DIR/Tak-Common.sh" ]; then
    echo "ERROR: Tak-Common.sh not found in $SCRIPT_DIR"; exit 1
fi
. "$SCRIPT_DIR/Tak-Common.sh"

show_help() {
    echo "Usage: $0 -p URL [-o DIR] [-t SEC] [-f FORMAT] [-q QUALITY] [-b BROWSER] [-a]"
    echo ""
    echo "  -p URL       Playlist URL (saved after first run)"
    echo "  -o DIR       Output directory (default: current)"
    echo "  -t SEC       Delay between downloads (default: 11)"
    echo "  -f FORMAT    $AUDIO_FORMATS $VIDEO_FORMATS (default: mp3)"
    echo "  -q QUALITY   low, mid, high (default: mid)"
    echo "  -b BROWSER   $VALID_BROWSERS (default: auto)"
    echo "  -c FILE      Cookies file (default: cookies.txt next to the scripts, if present)"
    echo "  -a           Archive recovery"
}

ARG_P=""; ARG_O=""; ARG_T=""; ARG_F=""; ARG_Q=""; ARG_B=""; ARG_C=""
HAS_P=0; HAS_T=0; HAS_F=0; HAS_Q=0; HAS_B=0; HAS_A=0
while getopts "p:o:t:f:q:b:c:ah" opt; do
    case $opt in
        p) ARG_P="$OPTARG"; HAS_P=1 ;;
        o) ARG_O="$OPTARG" ;;
        t) ARG_T="$OPTARG"; HAS_T=1 ;;
        f) ARG_F="$OPTARG"; HAS_F=1 ;;
        q) ARG_Q="$OPTARG"; HAS_Q=1 ;;
        b) ARG_B="$OPTARG"; HAS_B=1 ;;
        c) ARG_C="$OPTARG" ;;
        a) HAS_A=1 ;;
        h) show_help; exit 0 ;;
        *) show_help; exit 1 ;;
    esac
done

check_and_install_packages

OUTPUT_DIR=$(resolve_output_dir "$ARG_O")
TAK_DATA_PATH="$OUTPUT_DIR/$TAK_DATA_DIR"
mkdir -p "$TAK_DATA_PATH"
CONFIG_FILE="$TAK_DATA_PATH/download_config.json"

# command line > saved config > defaults
saved() { read_config "$CONFIG_FILE" "$1"; }
if [ $HAS_P -eq 1 ]; then PLAYLIST_URL="$ARG_P"; else PLAYLIST_URL="$(saved PlaylistUrl)"; fi
if [ $HAS_T -eq 1 ]; then SLEEP_INTERVAL="$ARG_T"; else SLEEP_INTERVAL="$(saved SleepInterval)"; SLEEP_INTERVAL="${SLEEP_INTERVAL:-11}"; fi
if [ $HAS_F -eq 1 ]; then FORMAT="$ARG_F"; else FORMAT="$(saved Format)"; FORMAT="${FORMAT:-mp3}"; fi
if [ $HAS_Q -eq 1 ]; then QUALITY="$ARG_Q"; else QUALITY="$(saved Quality)"; QUALITY="${QUALITY:-mid}"; fi
if [ $HAS_B -eq 1 ]; then BROWSER="$ARG_B"; else BROWSER="$(saved Browser)"; BROWSER="${BROWSER:-auto}"; fi
if [ $HAS_A -eq 1 ]; then ENABLE_ARCHIVE=true; else ENABLE_ARCHIVE="$(saved EnableArchive)"; fi
[ "$ENABLE_ARCHIVE" = true ] || ENABLE_ARCHIVE=false
FORMAT=$(lower "$FORMAT"); QUALITY=$(lower "$QUALITY"); BROWSER=$(lower "$BROWSER")

[ -z "$PLAYLIST_URL" ] && { err "ERROR: Playlist URL required (-p)"; exit 1; }
[[ "$PLAYLIST_URL" =~ ^https?:// ]] || { err "ERROR: Invalid playlist URL"; exit 1; }
[[ "$SLEEP_INTERVAL" =~ ^[0-9]+$ ]] || { err "ERROR: Invalid delay"; exit 1; }
[[ "$QUALITY" =~ ^(low|mid|high)$ ]] || { err "ERROR: Invalid quality '$QUALITY'"; exit 1; }
in_list "$FORMAT" "$AUDIO_FORMATS $VIDEO_FORMATS" || { err "ERROR: Unsupported format '$FORMAT'"; exit 1; }
in_list "$BROWSER" "$VALID_BROWSERS" || { err "ERROR: Unsupported browser '$BROWSER'"; exit 1; }

PLAYLIST_URL=$(echo "$PLAYLIST_URL" | sed -E 's/([?&])si=[^&]*&?/\1/; s/[?&]$//')
write_config "$CONFIG_FILE" "$PLAYLIST_URL" "$OUTPUT_DIR" "$SLEEP_INTERVAL" "$FORMAT" "$QUALITY" "$BROWSER" "$ENABLE_ARCHIVE"

install_ytdlp
install_deno
set_format_args "$FORMAT" "$QUALITY"

LOG_FILE="$TAK_DATA_PATH/downloaded_ids.txt"
FAILED_LOG="$TAK_DATA_PATH/failed_ids.txt"
RECOVERED_LOG="$TAK_DATA_PATH/recovered_ids.txt"
PERMANENTLY_FAILED_LOG="$TAK_DATA_PATH/permanently_failed_ids.txt"
VIDEO_IDS_FILE="$TAK_DATA_PATH/playlist_videos.txt"
STAGING_ROOT="$TAK_DATA_PATH/staging"
touch "$LOG_FILE" "$FAILED_LOG" "$RECOVERED_LOG" "$PERMANENTLY_FAILED_LOG"
mkdir -p "$STAGING_ROOT"

trap 'echo ""; warn "Stopped"; exit 130' INT TERM

ok "========================================="
ok "Tak Playlist Downloader"
ok "========================================="
echo "Output: $OUTPUT_DIR"
echo "Format: $FORMAT   Quality: $QUALITY   Delay: ${SLEEP_INTERVAL}s   Archive: $([ "$ENABLE_ARCHIVE" = true ] && echo on || echo off)"
init_cookies "$BROWSER" "$ARG_C"
echo ""

check_internet || wait_for_internet 3600

info "Fetching playlist..."
LIST_ARGS=(--flat-playlist --print "%(id)s" --extractor-args youtubetab:skip=authcheck -- "$PLAYLIST_URL")
ytdlp_with_cookies "${LIST_ARGS[@]}"; LIST_RC=$?
if [ $LIST_RC -ne 0 ] && cookies_active; then
    warn "  [!] $(error_summary "$YT_OUT")"
    warn "  Retrying without cookies"
    YT_OUT=$("$YTDLP" "${LIST_ARGS[@]}" 2>&1 </dev/null); LIST_RC=$?
fi
LIST_OUT="$YT_OUT"
echo "$LIST_OUT" | tr -d '\r' | grep -E '^[A-Za-z0-9_-]{11}$' | awk '!seen[$0]++' > "$VIDEO_IDS_FILE"
if [ ! -s "$VIDEO_IDS_FILE" ]; then
    err "ERROR: Could not get video IDs"
    err "  $(error_summary "$LIST_OUT")"
    exit 1
fi

TOTAL=$(wc -l < "$VIDEO_IDS_FILE" | tr -d ' ')
DONE_COUNT=$(cat "$LOG_FILE" "$RECOVERED_LOG" | grep -Fxf "$VIDEO_IDS_FILE" | sort -u | wc -l | tr -d ' ')
PERM_COUNT=$(grep -Fxf "$VIDEO_IDS_FILE" "$PERMANENTLY_FAILED_LOG" | wc -l | tr -d ' ')
FAIL_COUNT=$(grep -Fxf "$VIDEO_IDS_FILE" "$FAILED_LOG" | wc -l | tr -d ' ')
echo "Videos: $TOTAL   Downloaded: $DONE_COUNT   Failed: $FAIL_COUNT   Permanently failed: $PERM_COUNT"
echo ""

PROCESSED=0; YOUTUBE_SUCCESS=0; RECOVERED_VIDEOS=0; NEWLY_FAILED=0; NEWLY_PERMANENT=0
SKIPPED_ALREADY=0; SKIPPED_PERMANENT=0; SKIPPED_FAILED=0

# Read IDs from fd 3 so yt-dlp/ffmpeg can never consume the list from stdin
while IFS= read -r video_id <&3; do
    video_id=$(echo "$video_id" | tr -d '[:space:]')
    [ -z "$video_id" ] && continue
    PROCESSED=$((PROCESSED + 1))
    TAG="[$PROCESSED/$TOTAL]"

    if has_id "$video_id" "$LOG_FILE" || has_id "$video_id" "$RECOVERED_LOG"; then
        echo "$TAG SKIP: $video_id (already downloaded)"; SKIPPED_ALREADY=$((SKIPPED_ALREADY + 1)); continue
    fi
    if has_id "$video_id" "$PERMANENTLY_FAILED_LOG"; then
        echo "$TAG SKIP: $video_id (permanently failed)"; SKIPPED_PERMANENT=$((SKIPPED_PERMANENT + 1)); continue
    fi
    if [ "$ENABLE_ARCHIVE" = false ] && has_id "$video_id" "$FAILED_LOG"; then
        echo "$TAG SKIP: $video_id (failed earlier)"; SKIPPED_FAILED=$((SKIPPED_FAILED + 1)); continue
    fi

    echo ""
    warn "$TAG $video_id"
    check_internet || wait_for_internet 3600

    STAGING="$STAGING_ROOT/$video_id"
    mkdir -p "$STAGING"
    if youtube_download "$video_id" "$STAGING"; then
        if complete_staged "$STAGING" "$OUTPUT_DIR" "$FORMAT" "$QUALITY"; then
            ok "  [OK] $(basename "$FINAL_PATH")"
            add_id "$video_id" "$LOG_FILE"; remove_id "$video_id" "$FAILED_LOG"
            YOUTUBE_SUCCESS=$((YOUTUBE_SUCCESS + 1))
        else
            err "  [X] No output file"
            add_id "$video_id" "$FAILED_LOG"; NEWLY_FAILED=$((NEWLY_FAILED + 1))
        fi
    else
        err "  [X] $DL_MSG"
        if [ "$DL_KIND" = ratelimit ]; then
            add_id "$video_id" "$FAILED_LOG"
            stop_rate_limited
        elif [ "$DL_KIND" = unavailable ] && [ "$ENABLE_ARCHIVE" = true ]; then
            archive_download "$video_id" "$STAGING"; AR=$?
            if [ $AR -eq 0 ] && complete_staged "$STAGING" "$OUTPUT_DIR" "$FORMAT" "$QUALITY"; then
                ok "  [OK] Recovered: $(basename "$FINAL_PATH")"
                add_id "$video_id" "$LOG_FILE"; add_id "$video_id" "$RECOVERED_LOG"; remove_id "$video_id" "$FAILED_LOG"
                RECOVERED_VIDEOS=$((RECOVERED_VIDEOS + 1))
            elif [ $AR -eq 1 ]; then
                err "  [X] Permanently failed"
                add_id "$video_id" "$PERMANENTLY_FAILED_LOG"; remove_id "$video_id" "$FAILED_LOG"
                NEWLY_PERMANENT=$((NEWLY_PERMANENT + 1))
            else
                warn "  [!] Archive download failed"
                add_id "$video_id" "$FAILED_LOG"; NEWLY_FAILED=$((NEWLY_FAILED + 1))
            fi
        else
            add_id "$video_id" "$FAILED_LOG"; NEWLY_FAILED=$((NEWLY_FAILED + 1))
        fi
    fi
    rmdir "$STAGING" 2>/dev/null

    if [ "$SLEEP_INTERVAL" -gt 0 ] && [ "$PROCESSED" -lt "$TOTAL" ]; then
        sleep "$SLEEP_INTERVAL"
    fi
done 3< "$VIDEO_IDS_FILE"

echo ""
ok "========================================="
ok "Done"
ok "========================================="
ok "Downloaded: $YOUTUBE_SUCCESS"
[ "$ENABLE_ARCHIVE" = true ] && ok "Recovered: $RECOVERED_VIDEOS"
echo "Skipped: $((SKIPPED_ALREADY + SKIPPED_PERMANENT + SKIPPED_FAILED))"
warn "Failed: $NEWLY_FAILED"
[ "$ENABLE_ARCHIVE" = true ] && err "Permanently failed: $NEWLY_PERMANENT"
echo "Cookies: $(cookie_status)"
exit 0
