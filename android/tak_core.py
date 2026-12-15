"""
tak_core.py - Android download engine for Tak Playlist Downloader.

Python port of Tak-Common.sh / Download-Playlist.sh / Retry-Failed.sh that uses yt-dlp as a
library instead of shelling out to scripts. It reads and writes the same .TakData files, so a
music folder can be moved between the desktop and Android versions.

Android differences:
  * ffmpeg is the binary bundled by python-for-android (recipe 'ffmpeg' + 'ffpyplayer_codecs').
    That build has libshine instead of libmp3lame, so MP3 is encoded here rather than by yt-dlp -x.
  * The JavaScript runtime is QuickJS-NG (libqjs.so in the APK's native library folder),
    because deno has no Android build.
  * Cookies only come from a cookies.txt file; browser cookies can't be read on Android.
"""

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from datetime import datetime

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

TAK_DATA_DIR = ".TakData"
USER_AGENT = "TakPlaylistDownloader/1.2 (Android)"
AUDIO_FORMATS = ["mp3", "m4a", "aac", "flac", "wav", "opus"]
VIDEO_FORMATS = ["mp4", "webm", "mkv", "avi", "mov"]
COVER_FORMATS = ["mp3", "m4a", "flac"]
IGNORED_EXTENSIONS = {"part", "ytdl", "temp", "tmp", "jpg", "jpeg", "png", "webp", "json",
                      "description", "vtt", "srt", "ass", "lrc"}
ARCHIVE_API = "https://findyoutubevideo.thetechrobo.ca/api/v5/"

RATELIMIT_RE = re.compile(r"HTTP Error 429|rate.?limit|confirm you.{0,3}re not a bot|too many requests", re.I)
UNAVAILABLE_RE = re.compile(
    r"video unavailable|this video (has been|is) (removed|no longer available|unavailable|private)|"
    r"private video|account associated with this video has been terminated|removed by the uploader|"
    r"copyright (claim|grounds)|violating youtube|does not exist|video is not available", re.I)


# ---------- Android helpers ----------

def _android_context():
    try:
        from jnius import autoclass
        svc = autoclass("org.kivy.android.PythonService").mService
        if svc:
            return svc
        return autoclass("org.kivy.android.PythonActivity").mActivity
    except Exception:
        return None


def native_lib_dir():
    ctx = _android_context()
    try:
        return ctx.getApplicationInfo().nativeLibraryDir if ctx else ""
    except Exception:
        return ""


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [os.path.join(os.environ.get("ANDROID_APP_PATH", ""), ".bin", "ffmpeg"),
                  os.path.join(native_lib_dir(), "libffmpegbin.so")]
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return ""


def find_quickjs():
    path = os.path.join(native_lib_dir(), "libqjs.so")
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        return ""
    try:
        r = subprocess.run([path, "-e", "1"], capture_output=True, timeout=20)
        return path if r.returncode == 0 else ""
    except Exception:
        return ""


def media_scan(path):
    """Tell Android about a new file so music / gallery apps show it."""
    ctx = _android_context()
    if not ctx:
        return
    try:
        from jnius import autoclass
        autoclass("android.media.MediaScannerConnection").scanFile(ctx, [path], None, None)
    except Exception:
        pass


# ---------- small helpers (same behaviour as Tak-Common.sh) ----------

def read_ids(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip()]
    except FileNotFoundError:
        return []


def has_id(vid, path):
    return vid in read_ids(path)


def add_id(vid, path):
    if not has_id(vid, path):
        with open(path, "a", encoding="utf-8") as f:
            f.write(vid + "\n")


def remove_id(vid, path):
    ids = read_ids(path)
    if vid in ids:
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(i + "\n" for i in ids if i != vid)


def error_kind(text):
    if RATELIMIT_RE.search(text):
        return "ratelimit"
    if UNAVAILABLE_RE.search(text):
        return "unavailable"
    return "other"


def error_summary(text):
    lines = [l for l in text.splitlines() if l.strip()]
    errs = [l for l in lines if l.startswith("ERROR:")]
    return ((errs or lines or [""])[-1])[:200]


def unique_path(folder, base, ext):
    c, n = os.path.join(folder, f"{base}.{ext}"), 1
    while os.path.exists(c):
        c = os.path.join(folder, f"{base} ({n}).{ext}")
        n += 1
    return c


def staged_media(folder, fmt=""):
    best, best_size = "", -1
    if not os.path.isdir(folder):
        return ""
    for name in os.listdir(folder):
        p = os.path.join(folder, name)
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if not os.path.isfile(p) or os.path.getsize(p) == 0 or ext in IGNORED_EXTENSIONS:
            continue
        if fmt and ext == fmt:
            return p
        if os.path.getsize(p) > best_size:
            best, best_size = p, os.path.getsize(p)
    return best


def staged_thumbnail(folder):
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if name.lower().endswith((".jpg", ".jpeg")):
            return os.path.join(folder, name)
    return ""


class _Collector:
    """yt-dlp logger that keeps every message so errors can be classified."""
    def __init__(self, log):
        self.log, self.text = log, []

    def debug(self, msg):
        if not msg.startswith("[debug]"):
            self.text.append(msg)

    def info(self, msg):
        self.text.append(msg)

    def warning(self, msg):
        self.text.append("WARNING: " + msg)

    def error(self, msg):
        self.text.append(msg)

    def dump(self):
        return "\n".join(self.text)


# ---------- engine ----------

class Engine:
    def __init__(self, log, stop_event, progress=None):
        self.log = log                    # log(text, level) level: info|ok|warn|err
        self.stop = stop_event            # threading.Event
        self.progress = progress or (lambda done, total: None)
        self.ffmpeg = find_ffmpeg()
        self.qjs = find_quickjs()

    # ----- setup -----
    def _prepare(self, cfg):
        self.out = cfg["output_dir"]
        self.fmt = cfg.get("format", "mp3").lower()
        self.quality = cfg.get("quality", "mid").lower()
        self.delay = int(cfg.get("delay", 11))
        self.archive = bool(cfg.get("enable_archive", False))
        self.cookies = cfg.get("cookies_file") or ""
        os.makedirs(self.out, exist_ok=True)
        self.data = os.path.join(self.out, TAK_DATA_DIR)
        self.staging_root = os.path.join(self.data, "staging")
        os.makedirs(self.staging_root, exist_ok=True)
        self.done_log = os.path.join(self.data, "downloaded_ids.txt")
        self.failed_log = os.path.join(self.data, "failed_ids.txt")
        self.recovered_log = os.path.join(self.data, "recovered_ids.txt")
        self.perm_log = os.path.join(self.data, "permanently_failed_ids.txt")
        for p in (self.done_log, self.failed_log, self.recovered_log, self.perm_log):
            open(p, "a").close()
        if not self.ffmpeg:
            self.log("[!] ffmpeg not found, conversion will fail", "err")
        if not self.qjs:
            self.log("[!] QuickJS not available, YouTube may offer fewer formats", "warn")
        if self.cookies and not os.path.isfile(self.cookies):
            self.log(f"[!] Cookies file not found: {self.cookies}", "warn")
            self.cookies = ""
        self.log(f"Cookies: {'file ' + self.cookies if self.cookies else 'none'}", "info")

    def _write_config(self, url):
        path = os.path.join(self.data, "download_config.json")
        cfg = {"PlaylistUrl": url, "OutputDir": self.out, "SleepInterval": self.delay,
               "Format": self.fmt, "Quality": self.quality, "Browser": "none",
               "EnableArchive": self.archive, "LastUpdated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(path + ".tmp", path)

    def _base_opts(self, collector):
        def hook(_):
            if self.stop.is_set():
                raise DownloadCancelled("Stopped")
        opts = {"logger": collector, "quiet": True, "noprogress": True, "noplaylist": True,
                "trim_file_name": 150, "continuedl": True, "overwrites": False, "fixup": "warn",
                "extractor_args": {"youtubetab": {"skip": ["authcheck"]}},
                "progress_hooks": [hook]}
        if self.ffmpeg:
            opts["ffmpeg_location"] = self.ffmpeg
        if self.qjs:
            opts["js_runtimes"] = {"quickjs": {"path": self.qjs}}
            opts["remote_components"] = {"ejs:github"}
        if self.cookies:
            opts["cookiefile"] = self.cookies
        return opts

    def _format_opts(self):
        f, q = self.fmt, self.quality
        if f in AUDIO_FORMATS:
            sel = {"m4a": "bestaudio[ext=m4a]/bestaudio/best", "aac": "bestaudio[ext=m4a]/bestaudio/best",
                   "opus": "bestaudio[acodec=opus]/bestaudio/best"}.get(f, "bestaudio/best")
            return {"format": sel, "writethumbnail": f in COVER_FORMATS,
                    "postprocessors": [{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"}]
                    if f in COVER_FORMATS else []}
        sel = {"low": "worstvideo+worstaudio/worst", "high": "bestvideo+bestaudio/best"}.get(
            q, "bestvideo[height<=480]+bestaudio/best[height<=480]/best")
        opts = {"format": sel, "merge_output_format": f}
        if f == "mp4":
            opts["format_sort"] = ["ext:mp4:m4a"]
        elif f == "webm":
            opts["format_sort"] = ["ext:webm:webm"]
        return opts

    # ----- network -----
    def online(self):
        for url in ("https://www.youtube.com/generate_204", "https://www.google.com/generate_204"):
            try:
                urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=5)
                return True
            except Exception:
                pass
        return False

    def wait_online(self, max_seconds=3600):
        if self.online():
            return True
        self.log("[!] No internet connection, waiting...", "warn")
        waited = 0
        while not self.online():
            if self.stop.wait(30):
                return False
            waited += 30
            if max_seconds and waited >= max_seconds:
                self.log("No internet connection. Stopping.", "err")
                return False
        self.log("[OK] Back online", "ok")
        return True

    # ----- one video -----
    def _youtube_once(self, vid, staging):
        col = _Collector(self.log)
        opts = {**self._base_opts(col), **self._format_opts(),
                "outtmpl": os.path.join(staging, "%(uploader,channel|Unknown)s - %(title)s.%(ext)s")}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
            return "ok", "", info or {}
        except DownloadCancelled:
            raise
        except Exception as e:
            text = col.dump() + "\n" + str(e)
            if staged_media(staging) and "Postprocessing" in text:
                return "ok", "", {}   # media is there, only thumbnail conversion failed
            return error_kind(text), error_summary(text), {}

    def youtube_download(self, vid, staging):
        for wait in (120, 300, 600, 0):
            kind, msg, info = self._youtube_once(vid, staging)
            if kind != "ratelimit" or wait == 0:
                return kind, msg, info
            self.log(f"  [!] Blocked by YouTube, retrying in {wait // 60} min", "warn")
            if self.stop.wait(wait):
                raise DownloadCancelled("Stopped")
        return kind, msg, info

    # ----- archives -----
    def archive_info(self, vid):
        try:
            req = urllib.request.Request(ARCHIVE_API + vid, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            return "error", []
        if data.get("status") == "bad.id":
            return "notfound", []
        links, seen = [], set()
        for key in data.get("keys") or []:
            if not key.get("archived") or key.get("classname") == "YouTube":
                continue
            for a in key.get("available") or []:
                url = a.get("url") or ""
                c = a.get("contains") or {}
                kind = "video" if c.get("video") else "audio" if c.get("standalone_audio") else "meta"
                if re.match(r"^https?://\S+$", url) and url not in seen:
                    seen.add(url)
                    links.append((kind, key.get("name", ""), url))
        usable = [l for l in links if l[0] == "video"] + [l for l in links if l[0] == "audio"]
        if usable:
            return "found", usable
        if any(k.get("classname") == "YouTube" and k.get("archived") for k in data.get("keys") or []):
            return "onyoutube", []
        if links or (data.get("verdict") or {}).get("metaonly"):
            return "metaonly", []
        return "notfound", []

    def archive_download(self, vid, staging):
        """0 ok, 1 not archived, 2 error (same codes as the shell version)."""
        self.log("  -> Searching archives...", "info")
        status, links = self.archive_info(vid)
        urls = [u for k, _, u in links if self.fmt in AUDIO_FORMATS or k == "video"]
        if not urls:
            msgs = {"error": ("     [!] Archive lookup failed", 2), "onyoutube": ("     Still on YouTube, not archived", 2),
                    "found": ("     Only audio archived", 1), "metaonly": ("     Metadata only", 1)}
            text, code = msgs.get(status, ("     Not archived", 1))
            self.log(text, "warn")
            return code
        self.log(f"     Found {len(urls)} copies", "ok")
        for url in urls:
            self.log(f"     -> Downloading from {url.split('/')[2]}...", "info")
            col = _Collector(self.log)
            opts = {**self._base_opts(col), "outtmpl": os.path.join(
                staging, "%(uploader,channel|Unknown)s - %(title|" + vid + ")s.%(ext)s")}
            opts.pop("extractor_args", None)
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                if staged_media(staging):
                    return 0
            except DownloadCancelled:
                raise
            except Exception as e:
                self.log("     [X] " + error_summary(col.dump() + "\n" + str(e)), "warn")
        return 2

    # ----- finalize -----
    def _codec_args(self, src_ext):
        f, q = self.fmt, self.quality
        abr = {"low": "96k", "high": "320k"}.get(q, "192k")
        crf = {"low": "28", "high": "18"}.get(q, "23")
        if f == "mp3":
            return ["-c:a", "copy"] if src_ext == "mp3" else ["-c:a", "libshine", "-b:a", abr]
        if f in ("m4a", "aac"):
            return ["-c:a", "copy"] if src_ext in ("m4a", "aac") else ["-c:a", "aac", "-b:a", abr]
        if f == "opus":
            if src_ext in ("webm", "opus", "ogg"):
                return ["-c:a", "copy"]
            return ["-c:a", "opus", "-strict", "-2", "-b:a", {"low": "64k", "high": "192k"}.get(q, "128k")]
        if f == "flac":
            return ["-c:a", "flac"]
        if f == "wav":
            return ["-c:a", "pcm_s16le"]
        if src_ext == f:
            return ["-c", "copy"]
        if f == "webm":
            vc = {"low": "40", "high": "24"}.get(q, "32")
            return ["-c:v", "libvpx-vp9", "-crf", vc, "-b:v", "0", "-c:a", "libvorbis"]
        if f == "avi":
            return ["-c:v", "libx264", "-crf", crf, "-c:a", "libshine", "-b:a", abr]
        return ["-c:v", "libx264", "-crf", crf, "-preset", "veryfast", "-c:a", "aac", "-b:a", abr]

    def _run_ffmpeg(self, args):
        proc = subprocess.Popen([self.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + args,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        while proc.poll() is None:
            if self.stop.wait(0.5):
                proc.kill()
                raise DownloadCancelled("Stopped")
        err = proc.stderr.read() if proc.stderr else ""
        return proc.returncode == 0, err

    def complete_staged(self, staging, info):
        media = staged_media(staging, self.fmt)
        if not media:
            return ""
        name = os.path.basename(media)
        base, src_ext = name.rsplit(".", 1)[0], name.rsplit(".", 1)[-1].lower()
        target = unique_path(self.out, base, self.fmt)
        meta = []
        for k, v in (("title", info.get("title")), ("artist", info.get("uploader") or info.get("channel")),
                     ("date", (info.get("upload_date") or "")[:4]), ("comment", info.get("webpage_url"))):
            if v:
                meta += ["-metadata", f"{k}={v}"]
        if src_ext != self.fmt or meta:
            self.log(f"  -> Converting {src_ext} to {self.fmt}..." if src_ext != self.fmt
                     else "  -> Writing tags...", "info")
        thumb = staged_thumbnail(staging) if self.fmt in COVER_FORMATS else ""
        audio = self.fmt in AUDIO_FORMATS
        attempts = []
        if thumb:
            cover = ["-i", thumb, "-map", "0:a", "-map", "1:0", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic"]
            attempts.append(["-i", media] + cover)
        attempts.append(["-i", media] + (["-map", "0:a", "-vn"] if audio else []))
        for inputs in attempts:
            extra = ["-id3v2_version", "3"] if self.fmt == "mp3" else []
            ok, err = self._run_ffmpeg(inputs + self._codec_args(src_ext) + ["-map_metadata", "-1"] + meta + extra + [target])
            if ok and os.path.isfile(target) and os.path.getsize(target) > 0:
                shutil.rmtree(staging, ignore_errors=True)
                media_scan(target)
                return target
            if os.path.exists(target):
                os.remove(target)
            if err:
                self.log("     ffmpeg: " + err.strip().splitlines()[-1][:200], "warn")
        self.log(f"  [X] Conversion to {self.fmt} failed", "err")
        return ""

    # ----- shared per-video flow -----
    def _process(self, vid, use_archive, stats, retrying=False):
        staging = os.path.join(self.staging_root, vid)
        os.makedirs(staging, exist_ok=True)
        kind, msg, info = self.youtube_download(vid, staging)
        if kind == "ok":
            final = self.complete_staged(staging, info)
            if final:
                self.log(f"  [OK] {os.path.basename(final)}", "ok")
                add_id(vid, self.done_log); remove_id(vid, self.failed_log)
                stats["downloaded"] += 1
            else:
                self.log("  [X] No output file", "err")
                add_id(vid, self.failed_log); stats["failed"] += 1
        else:
            self.log(f"  [X] {msg}", "err")
            if kind == "ratelimit":
                add_id(vid, self.failed_log)
                return "stop"
            if kind == "unavailable" and use_archive:
                ar = self.archive_download(vid, staging)
                final = self.complete_staged(staging, {}) if ar == 0 else ""
                if final:
                    self.log(f"  [OK] Recovered: {os.path.basename(final)}", "ok")
                    add_id(vid, self.done_log); add_id(vid, self.recovered_log); remove_id(vid, self.failed_log)
                    stats["recovered"] += 1
                elif ar == 1:
                    self.log("  [X] Permanently failed", "err")
                    add_id(vid, self.perm_log); remove_id(vid, self.failed_log)
                    stats["permanent"] += 1
                else:
                    self.log("  [!] Archive download failed", "warn")
                    add_id(vid, self.failed_log); stats["failed"] += 1
            else:
                add_id(vid, self.failed_log); stats["failed"] += 1
        try:
            os.rmdir(staging)
        except OSError:
            pass
        return "ok"

    def _rate_limited(self):
        self.log("YouTube is still blocking requests. Stopped, run again later.", "err")
        if not self.cookies:
            self.log("Using a cookies file (Settings) usually helps.", "warn")

    def _summary(self, stats):
        self.log("=========================================", "ok")
        self.log(f"Downloaded: {stats['downloaded']}   Recovered: {stats['recovered']}", "ok")
        self.log(f"Failed: {stats['failed']}   Permanently failed: {stats['permanent']}", "warn")

    # ----- jobs -----
    def run_download(self, cfg):
        self._prepare(cfg)
        url = re.sub(r"([?&])si=[^&]*&?", r"\1", cfg["playlist_url"].strip()).rstrip("?&")
        if not re.match(r"^https?://", url):
            self.log("ERROR: Invalid playlist URL", "err"); return 1
        self._write_config(url)
        self.log(f"Output: {self.out}", "info")
        self.log(f"Format: {self.fmt}   Quality: {self.quality}   Delay: {self.delay}s   "
                 f"Archive: {'on' if self.archive else 'off'}", "info")
        if not self.wait_online():
            return 1
        self.log("Fetching playlist...", "info")
        col = _Collector(self.log)
        try:
            opts = {**self._base_opts(col), "extract_flat": "in_playlist", "noplaylist": False}
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(url, download=False) or {}
        except Exception as e:
            self.log("ERROR: Could not get video IDs", "err")
            self.log("  " + error_summary(col.dump() + "\n" + str(e)), "err"); return 1
        ids, seen = [], set()
        for e in data.get("entries") or [data]:
            vid = (e or {}).get("id") or ""
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) and vid not in seen:
                seen.add(vid); ids.append(vid)
        if not ids:
            self.log("ERROR: Could not get video IDs", "err"); return 1
        with open(os.path.join(self.data, "playlist_videos.txt"), "w", encoding="utf-8") as f:
            f.writelines(i + "\n" for i in ids)
        done = set(read_ids(self.done_log)) | set(read_ids(self.recovered_log))
        perm, failed = set(read_ids(self.perm_log)), set(read_ids(self.failed_log))
        self.log(f"Videos: {len(ids)}   Downloaded: {len(done & seen)}   Failed: {len(failed & seen)}   "
                 f"Permanently failed: {len(perm & seen)}", "info")
        stats = dict(downloaded=0, recovered=0, failed=0, permanent=0)
        try:
            for n, vid in enumerate(ids, 1):
                self.progress(n, len(ids))
                tag = f"[{n}/{len(ids)}]"
                if vid in done:
                    self.log(f"{tag} SKIP: {vid} (already downloaded)", "info"); continue
                if vid in perm:
                    self.log(f"{tag} SKIP: {vid} (permanently failed)", "info"); continue
                if not self.archive and vid in failed:
                    self.log(f"{tag} SKIP: {vid} (failed earlier)", "info"); continue
                self.log(f"{tag} {vid}", "warn")
                if not self.wait_online():
                    break
                if self._process(vid, self.archive, stats) == "stop":
                    self._rate_limited(); return 3
                if self.delay and n < len(ids) and self.stop.wait(self.delay):
                    raise DownloadCancelled("Stopped")
        except DownloadCancelled:
            self.log("Stopped", "warn")
        self._summary(stats)
        return 0

    def run_retry(self, cfg):
        self._prepare(cfg)
        resolved = set(read_ids(self.done_log)) | set(read_ids(self.recovered_log)) | set(read_ids(self.perm_log))
        ids = [i for i in dict.fromkeys(read_ids(self.failed_log)) if i not in resolved]
        with open(self.failed_log, "w", encoding="utf-8") as f:
            f.writelines(i + "\n" for i in ids)
        if not ids:
            self.log("Nothing to retry.", "ok"); return 0
        self.log(f"Retry Failed - videos: {len(ids)}", "ok")
        stats = dict(downloaded=0, recovered=0, failed=0, permanent=0)
        try:
            for n, vid in enumerate(ids, 1):
                self.progress(n, len(ids))
                self.log(f"[{n}/{len(ids)}] {vid}", "warn")
                if not self.wait_online(0):
                    break
                if self._process(vid, True, stats, retrying=True) == "stop":
                    self._rate_limited(); return 3
                if self.delay and n < len(ids) and self.stop.wait(self.delay):
                    raise DownloadCancelled("Stopped")
        except DownloadCancelled:
            self.log("Stopped", "warn")
        self._summary(stats)
        return 0
