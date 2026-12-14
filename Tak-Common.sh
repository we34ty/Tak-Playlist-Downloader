#!/bin/bash
# Tak-Common.sh - shared helpers for Download-Playlist.sh, Retry-Failed.sh and Check-Archive.sh
# Sourced, not executed. Compatible with bash 3.2+ (macOS).

TAK_DATA_DIR=".TakData"
USER_AGENT="TakPlaylistDownloader/1.2"
AUDIO_FORMATS="mp3 m4a aac flac wav opus"
VIDEO_FORMATS="mp4 webm mkv avi mov"
THUMBNAIL_FORMATS="mp3 m4a flac opus mp4 mkv mov"
VALID_BROWSERS="auto none firefox chrome chromium brave edge opera vivaldi safari"
IGNORED_EXTENSIONS="part ytdl temp tmp jpg jpeg png webp json description vtt srt ass lrc"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'
CYAN='\033[0;36m'; NC='\033[0m'

info()  { echo -e "${BLUE}$*${NC}"; }
ok()    { echo -e "${GREEN}$*${NC}"; }
warn()  { echo -e "${YELLOW}$*${NC}"; }
err()   { echo -e "${RED}$*${NC}"; }

in_list() { case " $2 " in *" $1 "*) return 0 ;; esac; return 1; }
lower()   { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

# ---------- tool directory (script dir if writable, else ~/.local/share) ----------
TOOLS_DIR="$SCRIPT_DIR"
if [ ! -w "$TOOLS_DIR" ]; then
    TOOLS_DIR="$HOME/.local/share/TakDownloader"
    mkdir -p "$TOOLS_DIR"
fi
export PATH="$TOOLS_DIR:$HOME/.deno/bin:$PATH"

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# download_with_progress URL OUTFILE NAME
# Prints "[DOWNLOAD] name: 45% (12/27 MB)" lines - the GUI parses them.
download_with_progress() {
    local url="$1" out="$2" name="$3" total size pct last=-5 pid
    total=$(curl -sIL --max-time 30 -A "$USER_AGENT" "$url" 2>/dev/null | tr -d '\r' \
            | awk 'tolower($1)=="content-length:" {v=$2} END {print v+0}')
    curl -fsSL --max-time 1800 -A "$USER_AGENT" -o "$out" "$url" </dev/null &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        sleep 1
        size=$(wc -c < "$out" 2>/dev/null | tr -d ' '); size=${size:-0}
        if [ "${total:-0}" -gt 0 ]; then
            pct=$((size * 100 / total))
            if [ "$pct" -ge $((last + 5)) ]; then
                echo "[DOWNLOAD] $name: $pct% ($((size / 1048576))/$((total / 1048576)) MB)"
                last=$pct
            fi
        else
            echo "[DOWNLOAD] $name: $((size / 1048576)) MB"
        fi
    done
    if ! wait "$pid"; then rm -f "$out"; return 1; fi
    [ "$last" -lt 100 ] && echo "[DOWNLOAD] $name: 100%"
    return 0
}

run_privileged() {
    # Never block on a password prompt when there is no terminal (e.g. started from the GUI)
    if [ "$(id -u)" -eq 0 ]; then "$@"
    elif [ -t 0 ]; then sudo "$@"
    else sudo -n "$@"; fi
}

check_and_install_packages() {
    local missing=() pkg os=""
    if [ -f /etc/os-release ]; then os=$(. /etc/os-release && echo "$ID"); else os=$(lower "$(uname -s)"); fi
    for pkg in ffmpeg curl jq python3; do
        command -v "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    done
    [ ${#missing[@]} -eq 0 ] && return 0
    warn "[SETUP] Installing: ${missing[*]}"
    case "$os" in
        ubuntu|debian|linuxmint|pop) run_privileged apt-get update && run_privileged apt-get install -y "${missing[@]}" ;;
        fedora|rhel|centos)          run_privileged dnf install -y "${missing[@]}" ;;
        arch|manjaro|endeavouros)    run_privileged pacman -S --noconfirm "${missing[@]}" ;;
        darwin)                      command -v brew >/dev/null 2>&1 && brew install "${missing[@]}" ;;
    esac
    for pkg in "${missing[@]}"; do
        if ! command -v "$pkg" >/dev/null 2>&1; then
            err "ERROR: $pkg not installed (sudo apt install $pkg)"
            exit 1
        fi
    done
}

install_ytdlp() {
    # Private copy of yt-dlp so it can self-update (distro packages are often outdated and refuse -U)
    YTDLP="$TOOLS_DIR/yt-dlp"
    if [ ! -x "$YTDLP" ]; then
        warn "[SETUP] Downloading yt-dlp"
        local base="https://github.com/yt-dlp/yt-dlp/releases/latest/download" expected actual
        if download_with_progress "$base/yt-dlp" "$YTDLP.download" "yt-dlp"; then
            expected=$(curl -fsSL --max-time 30 "$base/SHA2-256SUMS" 2>/dev/null | awk '$2=="yt-dlp"{print $1}')
            actual=$(sha256_of "$YTDLP.download")
            if [ -z "$expected" ]; then
                warn "[WARN] No checksum for yt-dlp, not verified"
            elif [ "$expected" != "$actual" ]; then
                err "[ERROR] Checksum mismatch for yt-dlp, file deleted"
                rm -f "$YTDLP.download"
            fi
            [ -f "$YTDLP.download" ] && mv "$YTDLP.download" "$YTDLP" && chmod +x "$YTDLP" && ok "[OK] yt-dlp installed"
        fi
    fi
    if [ -x "$YTDLP" ]; then
        info "[SETUP] Checking for yt-dlp updates..."
        "$YTDLP" -U 2>&1 | grep -Ei 'updated|up to date|error' | tail -1 | sed 's/^/  /'
    elif command -v yt-dlp >/dev/null 2>&1; then
        YTDLP="$(command -v yt-dlp)"
        warn "[WARN] Using system yt-dlp ($YTDLP), can't auto-update"
    else
        err "ERROR: yt-dlp not available"
        exit 1
    fi
}

install_deno() {
    # yt-dlp needs a JavaScript runtime for YouTube. Best effort.
    command -v deno >/dev/null 2>&1 && return 0
    local target arch os zip expected actual
    arch=$(uname -m); os=$(uname -s)
    case "$os-$arch" in
        Linux-x86_64)  target="x86_64-unknown-linux-gnu" ;;
        Linux-aarch64) target="aarch64-unknown-linux-gnu" ;;
        Darwin-x86_64) target="x86_64-apple-darwin" ;;
        Darwin-arm64)  target="aarch64-apple-darwin" ;;
        *) warn "[WARN] No Deno build for $os-$arch"; return 0 ;;
    esac
    warn "[SETUP] Downloading deno"
    zip="$TOOLS_DIR/deno-$target.zip"
    local url="https://github.com/denoland/deno/releases/latest/download/deno-$target.zip"
    if ! download_with_progress "$url" "$zip" "deno"; then
        warn "[WARN] Deno download failed"; return 0
    fi
    expected=$(curl -fsSL --max-time 30 "$url.sha256sum" 2>/dev/null | grep -Eo '^[0-9a-fA-F]{64}' | head -1 | tr '[:upper:]' '[:lower:]')
    actual=$(sha256_of "$zip")
    if [ -n "$expected" ] && [ "$expected" != "$actual" ]; then
        err "[ERROR] Checksum mismatch for deno, file deleted"; rm -f "$zip"; return 0
    fi
    [ -z "$expected" ] && warn "[WARN] No checksum for deno, not verified"
    if python3 -m zipfile -e "$zip" "$TOOLS_DIR" && chmod +x "$TOOLS_DIR/deno"; then
        ok "[OK] Deno installed"
    else
        warn "[WARN] Deno extract failed"
    fi
    rm -f "$zip"
}

# ---------- paths / config ----------
resolve_output_dir() {
    local dir="${1:-$(pwd)}"
    mkdir -p "$dir" || { err "ERROR: Cannot create directory: $dir"; exit 1; }
    (cd "$dir" && pwd)
}

read_config() {   # read_config FILE KEY  -> prints value or empty
    [ -f "$1" ] || return 0
    jq -r --arg k "$2" '.[$k] // empty' "$1" 2>/dev/null
}

write_config() {  # write_config FILE url outdir sleep format quality browser archive(true/false)
    local tmp="$1.tmp"
    jq -n --arg url "$2" --arg out "$3" --argjson sleep "$4" --arg fmt "$5" --arg q "$6" \
          --arg b "$7" --argjson arch "$8" --arg ts "$(date '+%Y-%m-%d %H:%M:%S')" \
        '{PlaylistUrl:$url, OutputDir:$out, SleepInterval:$sleep, Format:$fmt, Quality:$q, Browser:$b, EnableArchive:$arch, LastUpdated:$ts}' \
        > "$tmp" && mv "$tmp" "$1"
}

# ---------- id logs ----------
has_id()    { grep -Fxq -- "$1" "$2" 2>/dev/null; }
add_id()    { has_id "$1" "$2" || echo "$1" >> "$2"; }
remove_id() { [ -f "$2" ] || return 0; grep -Fxv -- "$1" "$2" > "$2.tmp"; mv "$2.tmp" "$2"; }

# ---------- network ----------
check_internet() {
    curl -s --head --max-time 5 https://www.youtube.com/generate_204 >/dev/null 2>&1 && return 0
    curl -s --head --max-time 5 https://www.google.com/generate_204 >/dev/null 2>&1 && return 0
    ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1
}

wait_for_internet() {   # wait_for_internet MAX_SECONDS (0 = forever)
    local max="${1:-3600}" elapsed=0
    warn "[!] No internet connection, waiting..."
    while ! check_internet; do
        sleep 30; elapsed=$((elapsed + 30))
        if [ "$max" -gt 0 ] && [ "$elapsed" -ge "$max" ]; then err "No internet connection. Exiting."; exit 1; fi
    done
    ok "[OK] Back online"
    sleep 5
}

# ---------- browser cookies ----------
# 'auto' tries every installed browser in order; a browser whose cookies can't be read is
# dropped once (with a single warning) and the run continues with the next one / without cookies.
COOKIE_NAMES=(); COOKIE_SPECS=(); COOKIE_INDEX=0

add_cookie_candidate() { COOKIE_NAMES+=("$1"); COOKIE_SPECS+=("$2"); }

find_installed_browsers() {
    local h="$HOME"
    if [ -d "$h/.mozilla/firefox" ]; then add_cookie_candidate firefox firefox
    elif [ -d "$h/snap/firefox/common/.mozilla/firefox" ]; then add_cookie_candidate firefox "firefox:$h/snap/firefox/common/.mozilla/firefox"
    elif [ -d "$h/.var/app/org.mozilla.firefox/.mozilla/firefox" ]; then add_cookie_candidate firefox "firefox:$h/.var/app/org.mozilla.firefox/.mozilla/firefox"
    elif [ -d "$h/Library/Application Support/Firefox" ]; then add_cookie_candidate firefox firefox; fi
    { [ -d "$h/.config/google-chrome" ] || [ -d "$h/Library/Application Support/Google/Chrome" ]; } && add_cookie_candidate chrome chrome
    if [ -d "$h/.config/chromium" ] || [ -d "$h/Library/Application Support/Chromium" ]; then add_cookie_candidate chromium chromium
    elif [ -d "$h/snap/chromium/common/chromium" ]; then add_cookie_candidate chromium "chromium:$h/snap/chromium/common/chromium/Default"; fi
    { [ -d "$h/.config/BraveSoftware/Brave-Browser" ] || [ -d "$h/Library/Application Support/BraveSoftware/Brave-Browser" ]; } && add_cookie_candidate brave brave
    { [ -d "$h/.config/microsoft-edge" ] || [ -d "$h/Library/Application Support/Microsoft Edge" ]; } && add_cookie_candidate edge edge
    { [ -d "$h/.config/vivaldi" ] || [ -d "$h/Library/Application Support/Vivaldi" ]; } && add_cookie_candidate vivaldi vivaldi
    { [ -d "$h/.config/opera" ] || [ -d "$h/Library/Application Support/com.operasoftware.Opera" ]; } && add_cookie_candidate opera opera
    [ -d "$h/Library/Cookies" ] && add_cookie_candidate safari safari
    return 0
}

# cookie_file_state FILE -> prints missing | invalid | loggedin | anonymous (also strips CRLF)
cookie_file_state() {
    [ -f "$1" ] || { echo missing; return; }
    head -n 1 "$1" | grep -Eq '^[[:space:]]*# (Netscape )?HTTP Cookie File' || { echo invalid; return; }
    if grep -q "$(printf '\r')" "$1"; then tr -d '\r' < "$1" > "$1.tmp" && mv "$1.tmp" "$1"; fi
    if awk -F'\t' 'NF >= 7 && $1 ~ /youtube\.com$/ && ($6 == "LOGIN_INFO" || $6 == "SAPISID" || $6 == "__Secure-3PAPISID") { f = 1 } END { exit !f }' "$1"; then
        echo loggedin
    else
        echo anonymous
    fi
}

init_cookies() {   # init_cookies BROWSER [COOKIE_FILE]
    # Priority: cookie file argument, then cookies.txt next to the scripts, then browser cookies. 'none' disables all.
    COOKIE_NAMES=(); COOKIE_SPECS=(); COOKIE_INDEX=0; COOKIE_FILE=""; COOKIE_LOGGED_IN=0
    if [ "$1" != none ]; then
        local file="${2:-$SCRIPT_DIR/cookies.txt}" state
        case "$file" in /*) ;; *) file="$(pwd)/$file" ;; esac
        if [ -n "$2" ] || [ -f "$file" ]; then
            state=$(cookie_file_state "$file")
            case "$state" in
                missing) warn "[!] Cookies file not found: $file" ;;
                invalid) warn "[!] Not a Netscape cookies file: $file" ;;
                *)
                    COOKIE_FILE="$file"
                    echo "Cookies: file $file"
                    if [ "$state" = loggedin ]; then COOKIE_LOGGED_IN=1; else warn "[!] Cookies file is not logged in to YouTube"; fi
                    return 0 ;;
            esac
        fi
    fi
    COOKIE_NAMES=(); COOKIE_SPECS=(); COOKIE_INDEX=0
    case "$1" in
        none) ;;
        auto) find_installed_browsers ;;
        *)    add_cookie_candidate "$1" "$1" ;;
    esac
    COOKIE_LOGGED_IN=0
    if [ ${#COOKIE_NAMES[@]} -eq 0 ]; then echo "Cookies: none"; return 0; fi

    # Pick the first browser that is logged in to YouTube; otherwise the first readable one
    echo "Checking browser cookies..."
    local i state chosen=-1 fallback=-1
    for i in "${!COOKIE_NAMES[@]}"; do
        state=$(browser_login_state "${COOKIE_SPECS[$i]}")
        case "$state" in
            loggedin)  echo "  ${COOKIE_NAMES[$i]}: logged in" ;;
            anonymous) echo "  ${COOKIE_NAMES[$i]}: not logged in" ;;
            *)         echo "  ${COOKIE_NAMES[$i]}: can't read cookies" ;;
        esac
        if [ "$state" = loggedin ]; then chosen=$i; break; fi
        if [ "$state" = anonymous ] && [ $fallback -lt 0 ]; then fallback=$i; fi
    done
    if [ $chosen -ge 0 ]; then COOKIE_LOGGED_IN=1; else chosen=$fallback; fi
    if [ $chosen -ge 0 ]; then
        COOKIE_NAMES=("${COOKIE_NAMES[$chosen]}"); COOKIE_SPECS=("${COOKIE_SPECS[$chosen]}")
        echo "Cookies: ${COOKIE_NAMES[0]}"
    else
        COOKIE_NAMES=(); COOKIE_SPECS=()
        echo "Cookies: none"
    fi
    [ $COOKIE_LOGGED_IN -eq 0 ] && warn "[!] No browser is logged in to YouTube"
    return 0
}

# browser_login_state SPEC -> prints loggedin | anonymous | error
# Exports the browser's cookies with yt-dlp, looks for YouTube login cookies, deletes the file.
browser_login_state() {
    local tmp out
    tmp="${TMPDIR:-/tmp}/tak-cookies-$$-$RANDOM.txt"
    out=$( (umask 077; "$YTDLP" --cookies-from-browser "$1" --cookies "$tmp" --skip-download --flat-playlist \
            --playlist-items 1 --no-warnings -- "https://www.youtube.com/feed/history" 2>&1 </dev/null) )
    if [ "$(error_kind "$out")" = cookies ] || [ ! -f "$tmp" ]; then rm -f "$tmp"; echo error; return; fi
    if awk -F'\t' 'NF >= 7 && $1 ~ /youtube\.com$/ && ($6 == "LOGIN_INFO" || $6 == "SAPISID" || $6 == "__Secure-3PAPISID") { f = 1 } END { exit !f }' "$tmp"; then
        echo loggedin
    else
        echo anonymous
    fi
    rm -f "$tmp"
}

cookies_active() { [ "$COOKIE_INDEX" -lt "${#COOKIE_NAMES[@]}" ]; }

cookie_status() {
    if [ -n "$COOKIE_FILE" ]; then echo "file"
    elif cookies_active; then echo "${COOKIE_NAMES[$COOKIE_INDEX]}"; else echo "none"; fi
}

skip_cookie_candidate() {
    warn "[!] Can't read ${COOKIE_NAMES[$COOKIE_INDEX]} cookies: $1"
    COOKIE_INDEX=$((COOKIE_INDEX + 1))
    if cookies_active; then warn "    Using ${COOKIE_NAMES[$COOKIE_INDEX]}"
    else warn "    Continuing without cookies"; fi
}

# ---------- yt-dlp ----------
set_format_args() {   # fills FORMAT_ARGS array
    local fmt="$1" quality="$2"
    FORMAT_ARGS=()
    if in_list "$fmt" "$AUDIO_FORMATS"; then
        local aq=2; [ "$quality" = low ] && aq=5; [ "$quality" = high ] && aq=0
        FORMAT_ARGS=(-f "bestaudio/best" -x --audio-format "$fmt" --audio-quality "$aq")
    else
        case "$quality" in
            low)  FORMAT_ARGS=(-f "worstvideo+worstaudio/worst") ;;
            high) FORMAT_ARGS=(-f "bestvideo+bestaudio/best") ;;
            *)    FORMAT_ARGS=(-f "bestvideo[height<=480]+bestaudio/best[height<=480]/best") ;;
        esac
        [ "$fmt" = mp4 ] && FORMAT_ARGS+=(-S "ext:mp4:m4a")
        [ "$fmt" = webm ] && FORMAT_ARGS+=(-S "ext:webm:webm")
        FORMAT_ARGS+=(--merge-output-format "$fmt")
    fi
    in_list "$fmt" "$THUMBNAIL_FORMATS" && FORMAT_ARGS+=(--embed-thumbnail)
    FORMAT_ARGS+=(--add-metadata)
}

error_kind() {   # error_kind "OUTPUT" -> unavailable | ratelimit | cookies | other
    local out="$1"
    if echo "$out" | grep -Eqi 'HTTP Error 429|rate.?limit|confirm you.{0,3}re not a bot|too many requests'; then echo ratelimit
    elif echo "$out" | grep -Eqi 'could not (copy|find|open|load).{0,60}cookie|failed to (decrypt|load cookies)|cookies? database|app.?bound|extracting cookies from .{0,30} failed|no secret ?key|keyring'; then echo cookies
    elif echo "$out" | grep -Eqi "video unavailable|this video (has been|is) (removed|no longer available|unavailable|private)|private video|account associated with this video has been terminated|removed by the uploader|copyright (claim|grounds)|violating youtube|does not exist|video is not available"; then echo unavailable
    else echo other; fi
}

error_summary() {
    local line
    line=$(echo "$1" | grep '^ERROR:' | tail -1)
    [ -z "$line" ] && line=$(echo "$1" | grep -v '^[[:space:]]*$' | tail -1)
    printf '%s' "${line:0:200}"
}

# ytdlp_with_cookies ARGS... -> sets YT_OUT, returns yt-dlp exit code
ytdlp_with_cookies() {
    local rc
    while true; do
        if [ -n "$COOKIE_FILE" ]; then
            # yt-dlp reads the file and writes refreshed cookies back into it
            YT_OUT=$("$YTDLP" --cookies "$COOKIE_FILE" "$@" 2>&1 </dev/null); rc=$?
        elif cookies_active; then
            YT_OUT=$("$YTDLP" --cookies-from-browser "${COOKIE_SPECS[$COOKIE_INDEX]}" "$@" 2>&1 </dev/null); rc=$?
        else
            YT_OUT=$("$YTDLP" "$@" 2>&1 </dev/null); rc=$?
        fi
        [ $rc -eq 0 ] && return 0
        if cookies_active && [ "$(error_kind "$YT_OUT")" = cookies ]; then
            skip_cookie_candidate "$(error_summary "$YT_OUT")"
            continue
        fi
        return $rc
    done
}

# youtube_download_once ID STAGING_DIR -> sets DL_KIND and DL_MSG, returns 0 on success
youtube_download_once() {
    local id="$1" staging="$2"
    if ytdlp_with_cookies --no-playlist --no-progress --newline --extractor-args youtubetab:skip=authcheck \
            --trim-filenames 150 --continue --no-overwrites \
            -o "$staging/%(uploader,channel|Unknown)s - %(title)s.%(ext)s" \
            "${FORMAT_ARGS[@]}" -- "https://www.youtube.com/watch?v=$id"; then
        DL_KIND=ok; DL_MSG=""; return 0
    fi
    DL_KIND=$(error_kind "$YT_OUT"); DL_MSG=$(error_summary "$YT_OUT")
    return 1
}

# youtube_download ID STAGING_DIR -> like youtube_download_once, but waits and retries when YouTube blocks requests
youtube_download() {
    local wait
    for wait in 120 300 600 0; do
        youtube_download_once "$1" "$2" && return 0
        [ "$DL_KIND" != ratelimit ] && return 1
        [ "$wait" -eq 0 ] && return 1
        warn "  [!] Blocked by YouTube, retrying in $((wait / 60)) min"
        sleep "$wait"
    done
    return 1
}

stop_rate_limited() {
    err "YouTube is still blocking requests. Stopped, run again later."
    [ "${COOKIE_LOGGED_IN:-0}" -eq 0 ] && warn "Logging in to YouTube in Firefox, or using a cookies file (-c), usually helps."
    exit 3
}

# ---------- archive aggregator ----------
# archive_info ID -> sets AI_STATUS (found|onyoutube|metaonly|notfound|error), AI_LINKS, AI_ERROR
# AI_LINKS: one "kind<TAB>source<TAB>url" line per usable copy, full videos first, then audio-only streams.
# Metadata pages, thumbnails and video-only streams are ignored.
archive_info() {
    local id="$1" response all
    AI_STATUS=error; AI_LINKS=""; AI_ERROR=""
    response=$(curl -sfL --max-time 60 -A "$USER_AGENT" "https://findyoutubevideo.thetechrobo.ca/api/v5/${id}" 2>/dev/null)
    if [ -z "$response" ] || ! echo "$response" | jq -e . >/dev/null 2>&1; then
        AI_ERROR="aggregator unavailable"; return 0
    fi
    if [ "$(echo "$response" | jq -r '.status // "ok"')" = "bad.id" ]; then AI_STATUS=notfound; AI_ERROR="invalid video id"; return 0; fi
    all=$(echo "$response" | jq -r '
        .keys[]? | select(.archived == true and .classname != "YouTube") | .name as $n | .available[]?
        | (if .contains.video == true then "video" elif .contains.standalone_audio == true then "audio" else "meta" end) as $k
        | "\($k)\t\($n)\t\(.url // "")"' | awk -F'\t' '$3 ~ /^https?:\/\/[^[:space:]]+$/ && !seen[$3]++')
    AI_LINKS=$( { echo "$all" | awk -F'\t' '$1 == "video"'; echo "$all" | awk -F'\t' '$1 == "audio"'; } | grep -v '^$')
    if [ -n "$AI_LINKS" ]; then AI_STATUS=found
    elif echo "$response" | jq -e '[.keys[]? | select(.classname == "YouTube" and .archived == true)] | length > 0' >/dev/null; then AI_STATUS=onyoutube
    elif echo "$all" | grep -q . || [ "$(echo "$response" | jq -r '.verdict.metaonly // false')" = "true" ]; then AI_STATUS=metaonly
    else AI_STATUS=notfound; fi
}

# archive_download ID STAGING_DIR -> returns 0 ok, 1 not found, 2 error. Audio-only copies are used for audio formats only.
archive_download() {
    local id="$1" staging="$2" urls url host out
    info "  -> Searching archives..."
    archive_info "$id"
    if in_list "$FORMAT" "$AUDIO_FORMATS"; then urls=$(echo "$AI_LINKS" | cut -f3)
    else urls=$(echo "$AI_LINKS" | awk -F'\t' '$1 == "video" { print $3 }'); fi
    urls=$(echo "$urls" | grep -v '^$')
    if [ -z "$urls" ]; then
        case "$AI_STATUS" in
            error)     warn "     [!] Archive lookup failed"; return 2 ;;
            onyoutube) warn "     Still on YouTube, not archived"; return 2 ;;
            found)     warn "     Only audio archived"; return 1 ;;
            metaonly)  warn "     Metadata only"; return 1 ;;
            *)         warn "     Not archived"; return 1 ;;
        esac
    fi
    ok "     Found $(echo "$urls" | wc -l | tr -d ' ') copies"
    while IFS= read -r url <&4; do
        host=$(echo "$url" | awk -F/ '{print $3}')
        info "     -> Downloading from $host..."
        out=$("$YTDLP" --no-playlist --no-progress --trim-filenames 150 \
              -o "$staging/%(uploader,channel|Unknown)s - %(title|${id})s.%(ext)s" -- "$url" 2>&1 </dev/null)
        if [ $? -eq 0 ] && [ -n "$(staged_media "$staging" "")" ]; then return 0; fi
        warn "     [X] $(error_summary "$out")"
    done 4<<< "$urls"
    return 2
}

# ---------- finalize ----------
unique_path() {   # unique_path DIR BASE EXT
    local c="$1/$2.$3" n=1
    while [ -e "$c" ]; do c="$1/$2 ($n).$3"; n=$((n + 1)); done
    printf '%s' "$c"
}

staged_media() {  # staged_media DIR FORMAT -> prints best media file path
    local dir="$1" fmt="$2" f ext best="" best_size=-1 size
    [ -d "$dir" ] || return 0
    for f in "$dir"/*; do
        [ -f "$f" ] && [ -s "$f" ] || continue
        ext=$(lower "${f##*.}")
        in_list "$ext" "$IGNORED_EXTENSIONS" && continue
        if [ -n "$fmt" ] && [ "$ext" = "$fmt" ]; then printf '%s' "$f"; return 0; fi
        size=$(wc -c < "$f" | tr -d ' ')
        if [ "$size" -gt "$best_size" ]; then best="$f"; best_size=$size; fi
    done
    printf '%s' "$best"
}

ffmpeg_args() {   # fills FF_ARGS
    local fmt="$1" quality="$2" abr=192k crf=23
    [ "$quality" = low ] && { abr=96k; crf=28; }
    [ "$quality" = high ] && { abr=320k; crf=18; }
    case "$fmt" in
        mp3)  FF_ARGS=(-vn -c:a libmp3lame -b:a "$abr") ;;
        m4a|aac) FF_ARGS=(-vn -c:a aac -b:a "$abr") ;;
        opus) local o=128k; [ "$quality" = low ] && o=64k; [ "$quality" = high ] && o=192k
              FF_ARGS=(-vn -c:a libopus -b:a "$o") ;;
        flac) FF_ARGS=(-vn -c:a flac) ;;
        wav)  FF_ARGS=(-vn -c:a pcm_s16le) ;;
        webm) local vc=32; [ "$quality" = low ] && vc=40; [ "$quality" = high ] && vc=24
              FF_ARGS=(-c:v libvpx-vp9 -crf "$vc" -b:v 0 -c:a libopus -b:a 128k) ;;
        avi)  FF_ARGS=(-c:v libx264 -crf "$crf" -c:a libmp3lame -b:a "$abr") ;;
        *)    FF_ARGS=(-c:v libx264 -crf "$crf" -preset medium -c:a aac -b:a "$abr") ;;
    esac
}

# complete_staged STAGING OUTPUT_DIR FORMAT QUALITY -> sets FINAL_PATH, returns 0 on success
complete_staged() {
    local staging="$1" outdir="$2" fmt="$3" quality="$4" file name base ext target
    FINAL_PATH=""
    file=$(staged_media "$staging" "$fmt")
    [ -z "$file" ] && return 1
    name=$(basename "$file"); base="${name%.*}"; ext=$(lower "${name##*.}")
    target=$(unique_path "$outdir" "$base" "$fmt")
    if [ "$ext" = "$fmt" ]; then
        mv -- "$file" "$target" || return 1
    else
        info "  -> Converting $ext to $fmt..."
        ffmpeg_args "$fmt" "$quality"
        if ! ffmpeg -nostdin -hide_banner -loglevel error -i "$file" -map_metadata 0 "${FF_ARGS[@]}" "$target" </dev/null \
           || [ ! -s "$target" ]; then
            rm -f -- "$target"
            err "  [X] Conversion to $fmt failed"
            return 1
        fi
    fi
    rm -rf -- "$staging"
    FINAL_PATH="$target"
    return 0
}
