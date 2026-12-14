#!/bin/bash
# Retry-Failed.sh - retries videos in .TakData/failed_ids.txt (YouTube, then archives)
# Requires Tak-Common.sh in the same folder.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "$SCRIPT_DIR/Tak-Common.sh" ]; then
    echo "ERROR: Tak-Common.sh not found in $SCRIPT_DIR"; exit 1
fi
. "$SCRIPT_DIR/Tak-Common.sh"

show_help() {
    echo "Usage: $0 [-o DIR] [-t SEC] [-f FORMAT] [-q QUALITY] [-b BROWSER]"
    echo ""
    echo "  -o DIR       Music folder (default: current)"
    echo "  -t SEC       Delay between retries"
    echo "  -f FORMAT    Output format"
    echo "  -q QUALITY   low, mid, high"
    echo "  -b BROWSER   $VALID_BROWSERS"
    echo "  -c FILE      Cookies file (default: cookies.txt next to the scripts, if present)"
    echo ""
    echo "Defaults come from the folder's saved settings."
}

ARG_O=""; ARG_T=""; ARG_F=""; ARG_Q=""; ARG_B=""; ARG_C=""
HAS_T=0; HAS_F=0; HAS_Q=0; HAS_B=0
while getopts "o:t:f:q:b:c:h" opt; do
    case $opt in
        o) ARG_O="$OPTARG" ;;
        t) ARG_T="$OPTARG"; HAS_T=1 ;;
        f) ARG_F="$OPTARG"; HAS_F=1 ;;
        q) ARG_Q="$OPTARG"; HAS_Q=1 ;;
        b) ARG_B="$OPTARG"; HAS_B=1 ;;
        c) ARG_C="$OPTARG" ;;
        h) show_help; exit 0 ;;
        *) show_help; exit 1 ;;
    esac
done

check_and_install_packages

OUTPUT_DIR=$(resolve_output_dir "$ARG_O")
TAK_DATA_PATH="$OUTPUT_DIR/$TAK_DATA_DIR"
mkdir -p "$TAK_DATA_PATH"
CONFIG_FILE="$TAK_DATA_PATH/download_config.json"

saved() { read_config "$CONFIG_FILE" "$1"; }
if [ $HAS_T -eq 1 ]; then SLEEP_INTERVAL="$ARG_T"; else SLEEP_INTERVAL="$(saved SleepInterval)"; SLEEP_INTERVAL="${SLEEP_INTERVAL:-11}"; fi
if [ $HAS_F -eq 1 ]; then FORMAT="$ARG_F"; else FORMAT="$(saved Format)"; FORMAT="${FORMAT:-mp3}"; fi
if [ $HAS_Q -eq 1 ]; then QUALITY="$ARG_Q"; else QUALITY="$(saved Quality)"; QUALITY="${QUALITY:-mid}"; fi
if [ $HAS_B -eq 1 ]; then BROWSER="$ARG_B"; else BROWSER="$(saved Browser)"; BROWSER="${BROWSER:-auto}"; fi
FORMAT=$(lower "$FORMAT"); QUALITY=$(lower "$QUALITY"); BROWSER=$(lower "$BROWSER")

[[ "$SLEEP_INTERVAL" =~ ^[0-9]+$ ]] || { err "ERROR: Invalid delay"; exit 1; }
[[ "$QUALITY" =~ ^(low|mid|high)$ ]] || { err "ERROR: Invalid quality '$QUALITY'"; exit 1; }
in_list "$FORMAT" "$AUDIO_FORMATS $VIDEO_FORMATS" || { err "ERROR: Unsupported format '$FORMAT'"; exit 1; }
in_list "$BROWSER" "$VALID_BROWSERS" || { err "ERROR: Unsupported browser '$BROWSER'"; exit 1; }

LOG_FILE="$TAK_DATA_PATH/downloaded_ids.txt"
FAILED_LOG="$TAK_DATA_PATH/failed_ids.txt"
RECOVERED_LOG="$TAK_DATA_PATH/recovered_ids.txt"
PERMANENTLY_FAILED_LOG="$TAK_DATA_PATH/permanently_failed_ids.txt"
STAGING_ROOT="$TAK_DATA_PATH/staging"
RETRY_LIST="$TAK_DATA_PATH/retry_list.tmp"
touch "$LOG_FILE" "$FAILED_LOG" "$RECOVERED_LOG" "$PERMANENTLY_FAILED_LOG"

ok "========================================="
ok "Retry Failed"
ok "========================================="
echo "Output: $OUTPUT_DIR"
echo "Format: $FORMAT   Quality: $QUALITY   Delay: ${SLEEP_INTERVAL}s"
echo ""

# Drop entries that are already resolved
: > "$RETRY_LIST"
while IFS= read -r video_id <&3; do
    video_id=$(echo "$video_id" | tr -d '[:space:]')
    [ -z "$video_id" ] && continue
    if has_id "$video_id" "$LOG_FILE" || has_id "$video_id" "$RECOVERED_LOG" || has_id "$video_id" "$PERMANENTLY_FAILED_LOG"; then
        continue
    fi
    add_id "$video_id" "$RETRY_LIST"
done 3< "$FAILED_LOG"
cp "$RETRY_LIST" "$FAILED_LOG"

TOTAL=$(wc -l < "$RETRY_LIST" | tr -d ' ')
if [ "$TOTAL" -eq 0 ]; then
    rm -f "$RETRY_LIST"
    ok "Nothing to retry."
    exit 0
fi

trap 'echo ""; warn "Stopped"; rm -f "$RETRY_LIST"; exit 130' INT TERM

install_ytdlp
install_deno
set_format_args "$FORMAT" "$QUALITY"
init_cookies "$BROWSER" "$ARG_C"
mkdir -p "$STAGING_ROOT"
check_internet || wait_for_internet 0

echo "Videos: $TOTAL"

CURRENT=0; SUCCESS=0; RECOVERED=0; STILL_FAILED=0; NEWLY_PERMANENT=0

while IFS= read -r video_id <&3; do
    [ -z "$video_id" ] && continue
    CURRENT=$((CURRENT + 1))
    echo ""
    warn "[$CURRENT/$TOTAL] $video_id"
    check_internet || wait_for_internet 0

    STAGING="$STAGING_ROOT/$video_id"
    mkdir -p "$STAGING"
    if youtube_download "$video_id" "$STAGING"; then
        if complete_staged "$STAGING" "$OUTPUT_DIR" "$FORMAT" "$QUALITY"; then
            ok "  [OK] $(basename "$FINAL_PATH")"
            add_id "$video_id" "$LOG_FILE"; remove_id "$video_id" "$FAILED_LOG"
            SUCCESS=$((SUCCESS + 1))
        else
            warn "  [!] No output file"
            STILL_FAILED=$((STILL_FAILED + 1))
        fi
    elif [ "$DL_KIND" = ratelimit ]; then
        err "  [X] $DL_MSG"
        rm -f "$RETRY_LIST"
        stop_rate_limited
    elif [ "$DL_KIND" != unavailable ]; then
        err "  [X] $DL_MSG"
        STILL_FAILED=$((STILL_FAILED + 1))
    else
        err "  [X] $DL_MSG"
        archive_download "$video_id" "$STAGING"; AR=$?
        if [ $AR -eq 0 ] && complete_staged "$STAGING" "$OUTPUT_DIR" "$FORMAT" "$QUALITY"; then
            ok "  [OK] Recovered: $(basename "$FINAL_PATH")"
            add_id "$video_id" "$LOG_FILE"; add_id "$video_id" "$RECOVERED_LOG"; remove_id "$video_id" "$FAILED_LOG"
            RECOVERED=$((RECOVERED + 1))
        elif [ $AR -eq 1 ]; then
            err "  [X] Permanently failed"
            add_id "$video_id" "$PERMANENTLY_FAILED_LOG"; remove_id "$video_id" "$FAILED_LOG"
            NEWLY_PERMANENT=$((NEWLY_PERMANENT + 1))
        else
            warn "  [!] Archive download failed"
            STILL_FAILED=$((STILL_FAILED + 1))
        fi
    fi
    rmdir "$STAGING" 2>/dev/null

    if [ "$SLEEP_INTERVAL" -gt 0 ] && [ "$CURRENT" -lt "$TOTAL" ]; then
        sleep "$SLEEP_INTERVAL"
    fi
done 3< "$RETRY_LIST"
rm -f "$RETRY_LIST"

echo ""
ok "========================================="
ok "Done"
ok "========================================="
ok "Downloaded: $SUCCESS"
ok "Recovered: $RECOVERED"
warn "Still failing: $STILL_FAILED"
err "Permanently failed: $NEWLY_PERMANENT"
echo "Cookies: $(cookie_status)"
exit 0
