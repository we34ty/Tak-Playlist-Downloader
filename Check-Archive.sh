#!/bin/bash
# Check-Archive.sh - checks which failed videos exist in web archives (no downloading)
# Requires Tak-Common.sh in the same folder.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "$SCRIPT_DIR/Tak-Common.sh" ]; then
    echo "ERROR: Tak-Common.sh not found next to this script ($SCRIPT_DIR)"; exit 1
fi
. "$SCRIPT_DIR/Tak-Common.sh"

show_help() {
    echo "Usage: $0 [-o DIR] [-s failed|permanent|all] [-v IDS] [-e FILE] [-t SEC]"
    echo ""
    echo "  -o DIR       Music folder (default: current)"
    echo "  -s SOURCE    failed, permanent or all (default: failed)"
    echo "  -v IDS       Comma separated video IDs"
    echo "  -e FILE      Export results ('default' = .TakData/archive_check_results.txt)"
    echo "  -t SEC       Delay between lookups (default: 1)"
}

ARG_O=""; SOURCE=failed; IDS_ARG=""; EXPORT=""; DELAY=1
while getopts "o:s:v:e:t:h" opt; do
    case $opt in
        o) ARG_O="$OPTARG" ;;
        s) SOURCE=$(lower "$OPTARG") ;;
        v) IDS_ARG="$OPTARG" ;;
        e) EXPORT="$OPTARG" ;;
        t) DELAY="$OPTARG" ;;
        h) show_help; exit 0 ;;
        *) show_help; exit 1 ;;
    esac
done

[[ "$DELAY" =~ ^[0-9]+$ ]] || { err "ERROR: Invalid delay"; exit 1; }
[[ "$SOURCE" =~ ^(failed|permanent|all)$ ]] || { err "ERROR: Invalid source '$SOURCE'"; exit 1; }
for cmd in curl jq; do
    command -v "$cmd" >/dev/null 2>&1 || { err "ERROR: $cmd not installed"; exit 1; }
done

OUTPUT_DIR=$(resolve_output_dir "$ARG_O")
TAK_DATA_PATH="$OUTPUT_DIR/$TAK_DATA_DIR"
ID_LIST=$(mktemp)
trap 'rm -f "$ID_LIST" "$ID_LIST.res"' EXIT

if [ -n "$IDS_ARG" ]; then
    echo "$IDS_ARG" | tr ', ' '\n\n' | grep -v '^$' > "$ID_LIST"
else
    case "$SOURCE" in
        failed)    FILES="failed_ids.txt" ;;
        permanent) FILES="permanently_failed_ids.txt" ;;
        *)         FILES="failed_ids.txt permanently_failed_ids.txt" ;;
    esac
    for f in $FILES; do
        if [ -f "$TAK_DATA_PATH/$f" ]; then tr -d '\r' < "$TAK_DATA_PATH/$f" | grep -v '^[[:space:]]*$' >> "$ID_LIST"
        else warn "Not found: $TAK_DATA_PATH/$f"; fi
    done
fi
awk '!seen[$0]++' "$ID_LIST" > "$ID_LIST.res" && mv "$ID_LIST.res" "$ID_LIST"
TOTAL=$(wc -l < "$ID_LIST" | tr -d ' ')
[ "$TOTAL" -eq 0 ] && { ok "Nothing to check."; exit 0; }

if [ "$EXPORT" = default ]; then
    mkdir -p "$TAK_DATA_PATH"; EXPORT="$TAK_DATA_PATH/archive_check_results.txt"
fi

ok "========================================="
ok "Archive Check"
ok "========================================="
echo "Videos: $TOTAL"
echo ""

RESULTS=$(mktemp)
FOUND=0; META=0; MISSING=0; ERRORS=0; I=0
while IFS= read -r id <&3; do
    I=$((I + 1))
    echo "[$I/$TOTAL] $id"
    archive_info "$id"
    title_part=""; [ -n "$AI_TITLE" ] && title_part=" - $AI_TITLE"
    case "$AI_STATUS" in
        found)
            FOUND=$((FOUND + 1))
            ok "    FOUND ($(echo "$AI_URLS" | wc -l | tr -d ' ') copies)$title_part"
            echo "$AI_URLS" | sed 's/^/      /'
            urls=$(echo "$AI_URLS" | tr '\n' ' ' | sed 's/ $//') ;;
        metaonly) META=$((META + 1)); warn "    METADATA ONLY$title_part"; urls="" ;;
        error)    ERRORS=$((ERRORS + 1)); err "    ERROR: $AI_ERROR"; urls="error: $AI_ERROR" ;;
        *)        MISSING=$((MISSING + 1)); echo "    not archived"; urls="" ;;
    esac
    printf '%s\t%s\t%s\t%s\n' "$(echo "$AI_STATUS" | tr '[:lower:]' '[:upper:]')" "$id" "$AI_TITLE" "$urls" >> "$RESULTS"
    [ "$DELAY" -gt 0 ] && [ "$I" -lt "$TOTAL" ] && sleep "$DELAY"
done 3< "$ID_LIST"

echo ""
ok "========================================="
echo "Checked: $TOTAL"
ok "Found: $FOUND"
warn "Metadata only: $META"
echo "Not archived: $MISSING"
[ "$ERRORS" -gt 0 ] && err "Errors: $ERRORS"

if [ -n "$EXPORT" ]; then
    if {
        echo "Tak Playlist Downloader - Archive Check"
        echo "Date: $(date '+%Y-%m-%d %H:%M:%S')"
        echo "Folder: $OUTPUT_DIR"
        echo "Checked: $TOTAL  Found: $FOUND  Metadata only: $META  Not archived: $MISSING  Errors: $ERRORS"
        echo ""
        printf 'STATUS\tVIDEO_ID\tTITLE\tURLS\n'
        cat "$RESULTS"
    } > "$EXPORT"; then
        ok "Exported: $EXPORT"
    else
        err "ERROR: Could not write $EXPORT"; rm -f "$RESULTS"; exit 1
    fi
fi
rm -f "$RESULTS"
exit 0
