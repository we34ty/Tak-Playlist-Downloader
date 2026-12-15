#!/usr/bin/env python3
"""
Tak Playlist Downloader - GUI
Cross-platform front end for the Download-Playlist and Retry-Failed scripts.
"""

import os
import sys
import json
import re
import signal
import platform
import subprocess
import threading
import uuid
import queue
import atexit
import webbrowser
import urllib.request
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from pathlib import Path
from datetime import datetime, time, timedelta
import time as time_module
import shutil
import hashlib
import tempfile
import zipfile
import tarfile

IS_WINDOWS = platform.system() == "Windows"

# Sharp text on scaled (125%/150%) Windows displays. Must run before Tk is created.
if IS_WINDOWS:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

PYSTRAY_AVAILABLE = False
PYSTRAY_ERROR = ""
try:
    import pystray
    from PIL import Image, ImageDraw
    PYSTRAY_AVAILABLE = True
except Exception as _e:  # ImportError, or no usable backend (e.g. no display / AppIndicator on Linux)
    PYSTRAY_ERROR = str(_e)

FORMATS = ["mp3", "m4a", "aac", "opus", "flac", "wav", "mp4", "webm", "mkv", "avi", "mov"]
QUALITIES = ["low", "mid", "high"]
# Chromium-based browsers encrypt and lock their cookies on Windows, so only Firefox is offered there
if IS_WINDOWS:
    BROWSERS = ["auto", "none", "firefox"]
else:
    BROWSERS = ["auto", "none", "firefox", "chrome", "chromium", "edge", "brave", "opera", "vivaldi", "safari"]
SCHEDULE_TYPES = ["minutes", "hours", "days", "weeks", "months"]
COOKIE_HELP_URL = "https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies"
PROGRESS_RE = re.compile(r"\[\s*(\d+)\s*/\s*(\d+)\s*\]")
TOOL_RE = re.compile(r"^\[DOWNLOAD\]\s+(.+?):\s+(?:(\d+)%|([\d.]+) MB)")
STAGE_RE = re.compile(r"^(?:\[SETUP\]\s*)?(Fetching playlist|Checking for yt-dlp updates|Extracting ffmpeg|Installing missing packages)")
ANSI_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

APP_VERSION = "1.1.0"   # stamped from the git tag by CI, see build.yml below
GITHUB_REPO = "we34ty/Tak-Playlist-Downloader"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
UPDATE_CHECK_INTERVAL = timedelta(hours=24)


def parse_version(tag):
    """'v1.2.0', '1.2', '1.2.0-beta' -> (1, 2, 0). Unparseable -> (0, 0, 0)."""
    nums = [int(n) for n in re.findall(r"\d+", str(tag).split("-")[0])[:3]]
    return tuple(nums + [0] * (3 - len(nums)))

# Must match the file names the release job in build.yml uploads
UPDATE_ASSETS = {"Windows": "Tak-Playlist-Downloader-Windows.zip",
                 "Linux": "Tak-Playlist-Downloader-Linux.tar.gz"}
UPDATE_SCRIPTS = ["Download-Playlist", "Retry-Failed", "Check-Archive", "Tak-Common"]


def fetch_latest_release(timeout=10):
    """Latest published (non-draft, non-prerelease) GitHub release."""
    req = urllib.request.Request(RELEASES_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"TakPlaylistDownloader/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return {"version": (data.get("tag_name") or "").lstrip("vV"),
            "url": data.get("html_url") or RELEASES_PAGE,
            "notes": (data.get("body") or "").strip(),
            "assets": {a.get("name"): {"url": a.get("browser_download_url"),
                                       "size": a.get("size") or 0,
                                       "digest": a.get("digest") or ""}   # "sha256:..." on GitHub
                       for a in data.get("assets") or []}}


def download_file(url, dest, progress=None, timeout=30):
    """Stream url to dest. Returns (bytes written, sha256 hex)."""
    req = urllib.request.Request(url, headers={"User-Agent": f"TakPlaylistDownloader/{APP_VERSION}"})
    sha, done = hashlib.sha256(), 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return done, sha.hexdigest()


def read_update_members(archive_path, wanted):
    """{name: bytes} for the wanted files at the archive root. Nothing is extracted to disk,
    so a malformed archive can't write outside the program folder."""
    found = {}
    if archive_path.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as z:
            for info in z.infolist():
                name = re.sub(r"^(\./)+", "", info.filename.replace("\\", "/"))
                if name in wanted and not info.is_dir():
                    found[name] = z.read(info)
    else:
        with tarfile.open(archive_path, "r:gz") as t:
            for m in t.getmembers():
                name = re.sub(r"^(\./)+", "", m.name)   # build.yml tars with "-C dist .", so names are "./X"
                if name in wanted and m.isfile():
                    found[name] = t.extractfile(m).read()
    return found

def strip_ansi_codes(text):
    return ANSI_RE.sub("", text)


def norm_dir(path):
    try:
        return os.path.normcase(os.path.abspath(path))
    except Exception:
        return path


def kill_process_tree(proc):
    """Stop a script together with the yt-dlp / ffmpeg processes it started."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def safe_int(value, default):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


class ScheduledTask:
    """A scheduled download task"""

    def __init__(self, task_id, name, playlist_url, output_dir, schedule_type="days", interval=1,
                 enable_time_window=False, start_hour="14", start_minute="00", end_hour="18", end_minute="00",
                 enable_specific_time=False, specific_hour="05", specific_minute="00",
                 format_type="mp3", quality="mid", enable_archive=False, enabled=True, sleep=11):
        self.id = task_id
        self.name = name
        self.playlist_url = playlist_url
        self.output_dir = output_dir
        self.schedule_type = schedule_type
        self.interval = interval
        self.enable_time_window = enable_time_window
        self.start_hour = start_hour
        self.start_minute = start_minute
        self.end_hour = end_hour
        self.end_minute = end_minute
        self.enable_specific_time = enable_specific_time
        self.specific_hour = specific_hour
        self.specific_minute = specific_minute
        self.format = format_type
        self.quality = quality
        self.enable_archive = enable_archive
        self.enabled = enabled
        self.sleep = sleep
        self.running = False
        self.process = None
        self.last_run = None
        self.last_completion_time = None
        self.last_start_time = None
        self.remaining_downloads = None
        self.interrupted = False

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "playlist_url": self.playlist_url, "output_dir": self.output_dir,
            "schedule_type": self.schedule_type, "interval": self.interval,
            "enable_time_window": self.enable_time_window, "start_hour": self.start_hour,
            "start_minute": self.start_minute, "end_hour": self.end_hour, "end_minute": self.end_minute,
            "enable_specific_time": self.enable_specific_time, "specific_hour": self.specific_hour,
            "specific_minute": self.specific_minute, "format": self.format, "quality": self.quality,
            "enable_archive": self.enable_archive, "enabled": self.enabled, "sleep": self.sleep,
            "last_run": self.last_run, "last_completion_time": self.last_completion_time,
            "last_start_time": self.last_start_time, "remaining_downloads": self.remaining_downloads,
            "interrupted": self.interrupted,
        }

    @classmethod
    def from_dict(cls, d):
        task = cls(
            task_id=d["id"], name=d.get("name", "Task"), playlist_url=d.get("playlist_url", ""),
            output_dir=d.get("output_dir", ""), schedule_type=d.get("schedule_type", "days"),
            interval=safe_int(d.get("interval"), 1), enable_time_window=d.get("enable_time_window", False),
            start_hour=d.get("start_hour", "14"), start_minute=d.get("start_minute", "00"),
            end_hour=d.get("end_hour", "18"), end_minute=d.get("end_minute", "00"),
            enable_specific_time=d.get("enable_specific_time", False),
            specific_hour=d.get("specific_hour", "05"), specific_minute=d.get("specific_minute", "00"),
            format_type=d.get("format", "mp3"), quality=d.get("quality", "mid"),
            enable_archive=d.get("enable_archive", False), enabled=d.get("enabled", True),
            sleep=safe_int(d.get("sleep"), 11),
        )
        task.last_run = d.get("last_run")
        task.last_completion_time = d.get("last_completion_time")
        task.last_start_time = d.get("last_start_time")
        task.remaining_downloads = d.get("remaining_downloads")
        task.interrupted = d.get("interrupted", False)
        return task

    def interval_delta(self):
        n = max(1, safe_int(self.interval, 1))
        return {
            "minutes": timedelta(minutes=n), "hours": timedelta(hours=n), "days": timedelta(days=n),
            "weeks": timedelta(weeks=n), "months": timedelta(days=30 * n),
        }.get(self.schedule_type, timedelta(days=n))

    def _last_completion(self):
        try:
            return datetime.fromisoformat(self.last_completion_time) if self.last_completion_time else None
        except ValueError:
            return None

    def next_window_start(self, now):
        start = now.replace(hour=int(self.start_hour), minute=int(self.start_minute), second=0, microsecond=0)
        return start if start > now else start + timedelta(days=1)

    def is_within_time_window(self, now=None):
        if not self.enable_time_window:
            return True
        now = now or datetime.now()
        current = now.time()
        start = time(int(self.start_hour), int(self.start_minute))
        end = time(int(self.end_hour), int(self.end_minute))
        if start <= end:
            return start <= current <= end
        return current >= start or current <= end

    def next_run_time(self, now=None):
        """When the task should run next, honouring interval, specific time and time window."""
        now = now or datetime.now()
        last = self._last_completion()
        if self.enable_specific_time:
            base = now
            if last and self.schedule_type in ("days", "weeks", "months"):
                # e.g. "every 2 days at 05:00": not before last run + interval (12h slack for drift)
                base = max(now, last + self.interval_delta() - timedelta(hours=12))
            target = base.replace(hour=int(self.specific_hour), minute=int(self.specific_minute),
                                  second=0, microsecond=0)
            if target <= base:
                target += timedelta(days=1)
            return target
        candidate = now if last is None else max(now, last + self.interval_delta())
        if self.enable_time_window and not self.is_within_time_window(candidate):
            candidate = self.next_window_start(candidate)
        return candidate


class YouTubeDownloaderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Tak Playlist Downloader")
        self._set_initial_geometry()

        start_minimized = "--minimized" in sys.argv

        # Thread -> UI marshalling: worker threads never touch widgets directly
        self.ui_queue = queue.Queue()

        self.tray_icon = None
        self.tray_running = False
        self.minimized_to_tray = False

        self.scheduler_running = False
        self.scheduler_lock = threading.RLock()
        self.tasks_file_lock = threading.Lock()
        self.tasks = {}
        self.scheduled_timers = []
        self.display_to_task_id = {}
        self.task_colors = {}
        self._last_task_save = 0.0

        self.processes = {}        # "download"/"retry" -> Popen
        self.busy_dirs = {}        # normalized output dir -> description
        self.busy_lock = threading.Lock()
        self.wayback_running = False
        self.wayback_generation = 0
        self._settings_after_id = None
        self._loading = True

        self.dark_mode = tk.BooleanVar(value=False)
        self.browser_var = tk.StringVar(value="auto")
        self.cookie_file_var = tk.StringVar(value="")
        # Tray on by default on Windows; opt-in on Linux (needs a desktop with a system tray)
        self.tray_var = tk.BooleanVar(value=IS_WINDOWS and PYSTRAY_AVAILABLE)

        self.script_ext = ".ps1" if IS_WINDOWS else ".sh"
        self.config_dir = self.get_config_dir()
        self.settings_file = self.config_dir / "tak_downloader_settings.json"
        self.tasks_file = self.config_dir / "tak_downloader_tasks.json"
        if getattr(sys, "frozen", False):
            self.script_dir = Path(os.path.dirname(sys.executable))
        else:
            self.script_dir = Path(__file__).resolve().parent
        self.current_browse_dir = str(Path.cwd())
        self.tak_data_dir = ".TakData"

        self.check_updates_var = tk.BooleanVar(value=True)
        self.skipped_version = ""
        self.dismissed_version = ""
        self.latest_release = None
        self.update_available = False
        self.last_update_check = None
        self.updating = False

        self.setup_ui()
        self.setup_styles()
        self.load_settings()
        self.load_tasks()
        self._loading = False

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.root.after(50, self._drain_ui_queue)
        if self.tray_enabled:
            self.root.after(100, self.setup_tray)
        self.check_and_start_scheduler()
        self.root.after(5000, lambda: self.auto_check_for_updates(first=True))
        if getattr(sys, "frozen", False):
            # Delay so the previous instance has fully exited and released its .exe
            self.root.after(10000, self._cleanup_old_update)
        atexit.register(self.cleanup)
        if start_minimized:
            self.root.after(300, self.minimize_to_tray)

    # ---------- infrastructure ----------
    def _set_initial_geometry(self):
        scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(int(1100 * scale), sw - 40)
        h = min(int(800 * scale), sh - 80)
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.root.minsize(min(int(820 * scale), w), min(int(560 * scale), h))

    def ui(self, func, *args):
        """Run func(*args) on the Tk main thread."""
        self.ui_queue.put((func, args))

    def _drain_ui_queue(self):
        try:
            for _ in range(500):
                func, args = self.ui_queue.get_nowait()
                try:
                    func(*args)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        self.root.after(50, self._drain_ui_queue)

    def get_config_dir(self):
        if IS_WINDOWS:
            base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        d = base / "TakDownloader"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def claim_dir(self, path, owner):
        key = norm_dir(path)
        with self.busy_lock:
            if key in self.busy_dirs:
                return self.busy_dirs[key]
            self.busy_dirs[key] = owner
            return None

    def release_dir(self, path):
        with self.busy_lock:
            self.busy_dirs.pop(norm_dir(path), None)

    # ---------- theme ----------
    def palette(self):
        if self.dark_mode.get():
            return dict(bg="#2d2d2d", fg="#ffffff", select_bg="#0d7377", select_fg="#ffffff", hover_bg="#404040",
                        entry_bg="#3c3c3c", button_bg="#4a4a4a", trough_bg="#1e1e1e", border="#555555",
                        disabled_bg="#3a3a3a", disabled_fg="#8a8a8a", text_bg="#1f1f1f", text_fg="#e8e8e8",
                        muted="#a0a0a0", ok="#5fd35f", bad="#ff6b6b", warn="#e0c040")
        return dict(bg="#f0f0f0", fg="#000000", select_bg="#0078d4", select_fg="#ffffff", hover_bg="#e0e0e0",
                    entry_bg="#ffffff", button_bg="#e1e1e1", trough_bg="#d0d0d0", border="#b0b0b0",
                    disabled_bg="#d8d8d8", disabled_fg="#888888", text_bg="#ffffff", text_fg="#000000",
                    muted="#666666", ok="#1a7f1a", bad="#c62828", warn="#9a7400")

    def setup_styles(self):
        c = self.palette()
        self.colors = c
        s = self.style = ttk.Style()
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        self.root.configure(bg=c["bg"])
        s.configure(".", background=c["bg"], foreground=c["fg"], bordercolor=c["border"],
                    lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["trough_bg"],
                    fieldbackground=c["entry_bg"], selectbackground=c["select_bg"],
                    selectforeground=c["select_fg"], insertcolor=c["fg"])
        s.configure("TFrame", background=c["bg"])
        s.configure("TLabel", background=c["bg"], foreground=c["fg"])
        s.configure("Muted.TLabel", foreground=c["muted"])
        s.configure("Ok.TLabel", foreground=c["ok"])
        s.configure("Bad.TLabel", foreground=c["bad"])
        s.configure("Header.TLabel", font=("TkDefaultFont", 10, "bold"))
        s.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
        s.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
        s.configure("TButton", background=c["button_bg"], foreground=c["fg"], padding=(10, 4))
        s.configure("Update.TFrame", background=c["select_bg"])
        s.configure("Update.TLabel", background=c["select_bg"], foreground=c["select_fg"])
        s.map("TButton", background=[("disabled", c["disabled_bg"]), ("pressed", c["select_bg"]), ("active", c["hover_bg"])],
              foreground=[("disabled", c["disabled_fg"]), ("pressed", c["select_fg"])])
        for w in ("TEntry", "TCombobox", "TSpinbox"):
            s.configure(w, fieldbackground=c["entry_bg"], foreground=c["fg"], insertcolor=c["fg"],
                        arrowcolor=c["fg"], padding=3)
            s.map(w, fieldbackground=[("readonly", c["entry_bg"]), ("disabled", c["disabled_bg"])],
                  foreground=[("disabled", c["disabled_fg"]), ("readonly", c["fg"])],
                  selectbackground=[("readonly", c["entry_bg"])], selectforeground=[("readonly", c["fg"])])
        for w in ("TCheckbutton", "TRadiobutton"):
            s.configure(w, background=c["bg"], foreground=c["fg"], indicatorbackground=c["entry_bg"])
            s.map(w, background=[("active", c["bg"])], foreground=[("disabled", c["disabled_fg"])],
                  indicatorbackground=[("selected", c["select_bg"]), ("active", c["hover_bg"])])
        s.configure("TNotebook", background=c["bg"], borderwidth=0)
        s.configure("TNotebook.Tab", background=c["button_bg"], foreground=c["fg"], padding=(12, 5))
        s.map("TNotebook.Tab", background=[("selected", c["select_bg"]), ("active", c["hover_bg"])],
              foreground=[("selected", c["select_fg"])])
        s.configure("TProgressbar", background=c["select_bg"], troughcolor=c["trough_bg"])
        s.configure("Treeview", background=c["text_bg"], fieldbackground=c["text_bg"], foreground=c["text_fg"])
        s.map("Treeview", background=[("selected", c["select_bg"])], foreground=[("selected", c["select_fg"])])
        s.configure("Treeview.Heading", background=c["button_bg"], foreground=c["fg"])
        s.map("Treeview.Heading", background=[("active", c["hover_bg"])])
        for orient in ("Vertical", "Horizontal"):
            s.configure(f"{orient}.TScrollbar", background=c["button_bg"], troughcolor=c["trough_bg"], arrowcolor=c["fg"])
            s.map(f"{orient}.TScrollbar", background=[("active", c["hover_bg"])])
        # Combobox drop-down lists are plain Tk listboxes
        self.root.option_add("*TCombobox*Listbox.background", c["entry_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", c["fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", c["select_bg"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", c["select_fg"])

        for widget in self.text_widgets():
            widget.configure(bg=c["text_bg"], fg=c["text_fg"], insertbackground=c["text_fg"],
                             selectbackground=c["select_bg"], selectforeground=c["select_fg"],
                             relief="flat", bd=0, highlightthickness=1, highlightbackground=c["border"],
                             highlightcolor=c["border"])
            vbar = getattr(widget, "vbar", None)
            if vbar is not None:
                try:
                    vbar.configure(bg=c["button_bg"], troughcolor=c["trough_bg"], activebackground=c["hover_bg"])
                except tk.TclError:
                    pass
        for canvas in getattr(self, "canvases", []):
            try:
                canvas.configure(bg=c["bg"])
            except tk.TclError:
                pass
        if hasattr(self, "task_listbox"):
            self.task_listbox.configure(bg=c["text_bg"], fg=c["text_fg"], selectbackground=c["select_bg"],
                                        selectforeground=c["select_fg"], relief="flat", bd=0,
                                        highlightthickness=1, highlightbackground=c["border"])
        self._setup_listbox_colors()

    def text_widgets(self):
        names = ("download_status", "retry_status", "details_text", "task_logs", "wayback_results")
        return [getattr(self, n) for n in names if getattr(self, n, None) is not None]

    def _setup_listbox_colors(self):
        c = self.palette()
        self.task_colors = {"running": c["ok"], "interrupted": c["warn"], "enabled": c["text_fg"], "disabled": c["disabled_fg"]}
        if hasattr(self, "task_listbox"):
            self.update_task_list()

    def toggle_dark_mode(self):
        self.setup_styles()
        self.save_settings()

    def make_scrollable(self, parent):
        """Canvas + inner frame that stretches horizontally and scrolls with the wheel only while hovered."""
        canvas = tk.Canvas(parent, highlightthickness=0, bd=0, bg=self.palette()["bg"])
        vscroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=vscroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")

        canvas._tak_inner = inner
        if not hasattr(self, "canvases"):
            self.canvases = []
            # One global handler: scroll the scrollable canvas under the pointer (never a hidden one)
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.root.bind_all(seq, self._on_mousewheel, add="+")
        self.canvases.append(canvas)
        canvas.bind("<Destroy>", lambda e, cv=canvas: self.canvases.remove(cv) if cv in self.canvases else None)
        return inner

    def _on_mousewheel(self, event):
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
        except (tk.TclError, KeyError):
            return
        w = widget
        while w is not None:
            if isinstance(w, (tk.Text, tk.Listbox, ttk.Treeview)):
                return  # these scroll themselves
            if isinstance(w, tk.Canvas) and w in self.canvases:
                if w._tak_inner.winfo_height() <= w.winfo_height():
                    return
                if event.num == 4:
                    step = -3
                elif event.num == 5:
                    step = 3
                elif abs(event.delta) >= 120:
                    step = int(-event.delta / 120) * 3
                else:
                    step = -int(event.delta)
                w.yview_scroll(step, "units")
                return
            w = w.master

    # ---------- system tray ----------
    @property
    def tray_enabled(self):
        return PYSTRAY_AVAILABLE and self.tray_var.get()

    def toggle_tray(self):
        if self.tray_enabled:
            self.setup_tray()
        elif self.tray_icon is not None and not self.minimized_to_tray:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        self.save_settings()

    def setup_tray(self):
        if not self.tray_enabled or self.tray_icon is not None:
            return
        try:
            image = Image.new("RGBA", (64, 64), (33, 150, 243, 255))
            ImageDraw.Draw(image).polygon([(24, 16), (24, 48), (48, 32)], fill=(255, 255, 255, 255))
            self.tray_icon = pystray.Icon(
                "tak_downloader", image, "Tak Playlist Downloader",
                menu=pystray.Menu(
                    pystray.MenuItem("Update available - Install", lambda: (self.ui(self.restore_from_tray), self.ui(self.install_update)), visible=lambda item: self.update_available),
                    pystray.MenuItem("Show", lambda: self.ui(self.restore_from_tray), default=True),
                    pystray.MenuItem("Quit", lambda: self.ui(self.quit_application)),
                ))
        except Exception as e:
            print(f"Warning: could not create tray icon: {e}")
            self.tray_icon = None

    def minimize_to_tray(self):
        if not self.tray_enabled or self.tray_icon is None:
            self.root.iconify()
            return
        if self.minimized_to_tray:
            return
        self.minimized_to_tray = True
        self.root.withdraw()
        if not self.tray_running:
            self.tray_running = True
            threading.Thread(target=self._run_tray, daemon=True).start()

    def _run_tray(self):
        try:
            self.tray_icon.run()
        except Exception as e:
            print(f"Tray icon error: {e}")
        finally:
            self.tray_running = False

    def restore_from_tray(self):
        self.minimized_to_tray = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
            self.root.after(300, self.setup_tray)

    def on_closing(self):
        if self.tray_enabled and self.tray_icon is not None:
            self.minimize_to_tray()
            return
        busy = self.processes and any(p.poll() is None for p in self.processes.values())
        busy = busy or any(t.running for t in self.tasks.values())
        if busy and not messagebox.askyesno("Quit", "Downloads are still running. Stop them and quit?"):
            return
        self.quit_application()

    def quit_application(self):
        self.save_settings()
        self.save_tasks(force=True)
        self._stop_timers()
        self.scheduler_running = False
        self.cleanup()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def cleanup(self):
        self.scheduler_running = False
        for proc in list(self.processes.values()):
            kill_process_tree(proc)
        for task in list(self.tasks.values()):
            kill_process_tree(task.process)

    # ---------- UI ----------
    def setup_ui(self):
        main = ttk.Frame(self.root, padding=5)
        main.pack(fill=tk.BOTH, expand=True)
        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self.update_banner = ttk.Frame(main, style="Update.TFrame", padding=(10, 6))
        self.update_banner_label = ttk. Label(self.update_banner, style="Update.TLabel")
        self.update_banner_label.pack(side=tk.LEFT)
        self.update_buttons = []
        for text, cmd in (("Dismiss", self.hide_update_banner), ("Skip this version", self.skip_update),
                          ("What's new", self.show_release_notes), ("Update now", self.install_update)):
            b = ttk.Button(self.update_banner, text=text, command=cmd)
            b.pack(side=tk.RIGHT, padx=(5, 0))
            self.update_buttons.append(b)
        self.download_tab = ttk.Frame(self.notebook)
        self.retry_tab = ttk.Frame(self.notebook)
        self.wayback_tab = ttk.Frame(self.notebook)
        self.scheduler_tab = ttk.Frame(self.notebook)
        self.settings_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.download_tab, text="Download Playlist")
        self.notebook.add(self.retry_tab, text="Retry Failed")
        self.notebook.add(self.wayback_tab, text="Archive Check")
        self.notebook.add(self.scheduler_tab, text="Scheduler")
        self.notebook.add(self.settings_tab, text="Settings")
        self.setup_download_tab()
        self.setup_retry_tab()
        self.setup_wayback_tab()
        self.setup_scheduler_tab()
        self.setup_settings_tab()

    def _dir_row(self, parent, row, label):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=3, padx=(0, 6))
        entry = ttk.Entry(parent)
        entry.grid(row=row, column=1, sticky=tk.EW, pady=3)
        entry.bind("<KeyRelease>", lambda e: self.schedule_save_settings())
        ttk.Button(parent, text="Browse", command=lambda: self.browse_folder(entry)).grid(row=row, column=2, padx=3)
        ttk.Button(parent, text="Use Current", command=lambda: self.set_current_path(entry)).grid(row=row, column=3, padx=3)
        return entry

    def _combo(self, parent, values, width):
        cb = ttk.Combobox(parent, values=values, width=width, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.schedule_save_settings())
        return cb

    def _progress_area(self, parent, row):
        frame = ttk.LabelFrame(parent, text="Progress", padding=8)
        frame.grid(row=row, column=0, columnspan=4, sticky=tk.NSEW, pady=5)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        bar = ttk.Progressbar(frame, mode="determinate", maximum=100, value=0)
        bar.grid(row=0, column=0, sticky=tk.EW, pady=3)
        label = ttk.Label(frame, text="Idle", style="Muted.TLabel")
        label.grid(row=1, column=0, sticky=tk.W)
        text = scrolledtext.ScrolledText(frame, height=10, wrap=tk.WORD)
        text.grid(row=2, column=0, sticky=tk.NSEW, pady=3)
        parent.rowconfigure(row, weight=1)
        return bar, label, text

    def setup_download_tab(self):
        f = ttk.Frame(self.download_tab, padding=10)
        f.pack(fill=tk.BOTH, expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Playlist URL:").grid(row=0, column=0, sticky=tk.W, pady=3, padx=(0, 6))
        self.download_url = ttk.Entry(f)
        self.download_url.grid(row=0, column=1, columnspan=3, sticky=tk.EW, pady=3)
        self.download_url.bind("<KeyRelease>", lambda e: self.schedule_save_settings())
        self.download_output = self._dir_row(f, 1, "Output Directory:")

        opts = ttk.LabelFrame(f, text="Options", padding=8)
        opts.grid(row=3, column=0, columnspan=4, sticky=tk.EW, pady=5)
        opts.columnconfigure(4, weight=1)
        ttk.Label(opts, text="Delay (s):").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.download_sleep = ttk.Entry(opts, width=8)
        self.download_sleep.grid(row=0, column=1, sticky=tk.W, pady=3, padx=(4, 12))
        self.download_sleep.bind("<KeyRelease>", lambda e: self.schedule_save_settings())
        ttk.Label(opts, text="Format:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.download_format = self._combo(opts, FORMATS, 8)
        self.download_format.grid(row=1, column=1, sticky=tk.W, pady=3, padx=(4, 12))
        ttk.Label(opts, text="Quality:").grid(row=1, column=2, sticky=tk.W, pady=3)
        self.download_quality = self._combo(opts, QUALITIES, 8)
        self.download_quality.grid(row=1, column=3, sticky=tk.W, pady=3, padx=4)
        self.download_archive = tk.BooleanVar()
        ttk.Checkbutton(opts, text="Archive recovery", variable=self.download_archive,
                        command=self.schedule_save_settings).grid(row=2, column=0, columnspan=4, sticky=tk.W, pady=3)
        btns = ttk.Frame(opts)
        btns.grid(row=3, column=0, columnspan=5, sticky=tk.W, pady=(5, 0))
        ttk.Button(btns, text="Load Settings from Folder",
                   command=lambda: self.load_config_from_folder(self.download_output.get())).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Add to Scheduler", command=self.add_current_to_scheduler).pack(side=tk.LEFT)

        self.download_progress, self.download_progress_label, self.download_status = self._progress_area(f, 4)

        bf = ttk.Frame(f)
        bf.grid(row=5, column=0, columnspan=4, pady=8)
        self.download_btn = ttk.Button(bf, text="Start Download", command=lambda: self.run_script("download"))
        self.download_btn.pack(side=tk.LEFT, padx=5)
        self.download_stop_btn = ttk.Button(bf, text="Stop", state=tk.DISABLED, command=lambda: self.stop_script("download"))
        self.download_stop_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Clear Output", command=lambda: self.download_status.delete("1.0", tk.END)).pack(side=tk.LEFT, padx=5)

    def setup_retry_tab(self):
        f = ttk.Frame(self.retry_tab, padding=10)
        f.pack(fill=tk.BOTH, expand=True)
        f.columnconfigure(1, weight=1)
        self.retry_output = self._dir_row(f, 0, "Music Folder:")

        opts = ttk.LabelFrame(f, text="Options", padding=8)
        opts.grid(row=2, column=0, columnspan=4, sticky=tk.EW, pady=5)
        opts.columnconfigure(4, weight=1)
        ttk.Label(opts, text="Delay (s):").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.retry_sleep = ttk.Entry(opts, width=8)
        self.retry_sleep.grid(row=0, column=1, sticky=tk.W, pady=3, padx=(4, 12))
        self.retry_sleep.bind("<KeyRelease>", lambda e: self.schedule_save_settings())
        ttk.Label(opts, text="Format:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.retry_format = self._combo(opts, FORMATS, 8)
        self.retry_format.grid(row=1, column=1, sticky=tk.W, pady=3, padx=(4, 12))
        ttk.Label(opts, text="Quality:").grid(row=1, column=2, sticky=tk.W, pady=3)
        self.retry_quality = self._combo(opts, QUALITIES, 8)
        self.retry_quality.grid(row=1, column=3, sticky=tk.W, pady=3, padx=4)
        ttk.Button(opts, text="Load Settings from Folder",
                   command=lambda: self.load_config_from_folder(self.retry_output.get())).grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(5, 0))

        self.retry_progress, self.retry_progress_label, self.retry_status = self._progress_area(f, 3)

        bf = ttk.Frame(f)
        bf.grid(row=4, column=0, columnspan=4, pady=8)
        self.retry_btn = ttk.Button(bf, text="Start Retry", command=lambda: self.run_script("retry"))
        self.retry_btn.pack(side=tk.LEFT, padx=5)
        self.retry_stop_btn = ttk.Button(bf, text="Stop", state=tk.DISABLED, command=lambda: self.stop_script("retry"))
        self.retry_stop_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Clear Output", command=lambda: self.retry_status.delete("1.0", tk.END)).pack(side=tk.LEFT, padx=5)

    def setup_wayback_tab(self):
        f = ttk.Frame(self.wayback_tab, padding=10)
        f.pack(fill=tk.BOTH, expand=True)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(4, weight=1)
        self.wayback_output = self._dir_row(f, 0, "Music Folder:")

        src = ttk.LabelFrame(f, text="Check", padding=8)
        src.grid(row=1, column=0, columnspan=4, sticky=tk.EW, pady=5)
        self.wayback_source = tk.StringVar(value="failed")
        ttk.Radiobutton(src, text="Failed", variable=self.wayback_source,
                        value="failed").pack(side=tk.LEFT, padx=(0, 15))
        ttk.Radiobutton(src, text="Permanently failed",
                        variable=self.wayback_source, value="permanent").pack(side=tk.LEFT)

        bf = ttk.Frame(f)
        bf.grid(row=2, column=0, columnspan=4, pady=6)
        self.wayback_check_btn = ttk.Button(bf, text="Check Archives", command=self.run_wayback_check)
        self.wayback_check_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Stop", command=self.stop_wayback_check).pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Clear Results", command=self.clear_wayback).pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Copy All Links", command=self.copy_wayback_links).pack(side=tk.LEFT, padx=5)
        ttk.Button(bf, text="Export Results...", command=self.export_wayback_results).pack(side=tk.LEFT, padx=5)
        self.wayback_records = []

        self.wayback_progress = ttk.Progressbar(f, mode="determinate")
        self.wayback_progress.grid(row=3, column=0, columnspan=4, sticky=tk.EW, pady=3)

        rf = ttk.LabelFrame(f, text="Results", padding=8)
        rf.grid(row=4, column=0, columnspan=4, sticky=tk.NSEW, pady=5)
        rf.columnconfigure(0, weight=1)
        rf.rowconfigure(0, weight=1)
        cols = ("status", "video_id", "source", "url")
        self.wayback_tree = ttk.Treeview(rf, columns=cols, show="headings", height=10)
        for col, text, width, stretch in (("status", "Status", 130, False), ("video_id", "Video ID", 110, False),
                                          ("source", "Copies", 220, False), ("url", "URL", 450, True)):
            self.wayback_tree.heading(col, text=text)
            self.wayback_tree.column(col, width=width, minwidth=80, stretch=stretch)
        ys = ttk.Scrollbar(rf, orient="vertical", command=self.wayback_tree.yview)
        xs = ttk.Scrollbar(rf, orient="horizontal", command=self.wayback_tree.xview)
        self.wayback_tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.wayback_tree.grid(row=0, column=0, sticky=tk.NSEW)
        ys.grid(row=0, column=1, sticky=tk.NS)
        xs.grid(row=1, column=0, sticky=tk.EW)
        self.wayback_tree.bind("<Double-1>", self.open_wayback_url)

        self.wayback_results = scrolledtext.ScrolledText(f, height=6, wrap=tk.WORD)
        self.wayback_results.grid(row=5, column=0, columnspan=4, sticky=tk.EW, pady=5)

    def setup_scheduler_tab(self):
        main = ttk.Frame(self.scheduler_tab, padding=10)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1, uniform="sched")
        main.columnconfigure(1, weight=1, uniform="sched")
        main.rowconfigure(0, weight=1)

        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 5))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text="Scheduled Tasks", style="Header.TLabel").grid(row=0, column=0, sticky=tk.W, pady=5)
        lf = ttk.Frame(left)
        lf.grid(row=1, column=0, sticky=tk.NSEW)
        sb = ttk.Scrollbar(lf)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.task_listbox = tk.Listbox(lf, yscrollcommand=sb.set, height=12, selectmode=tk.SINGLE,
                                       activestyle="none", exportselection=False)
        self.task_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.task_listbox.yview)
        self.task_listbox.bind("<<ListboxSelect>>", self.on_task_select)
        self.task_listbox.bind("<Double-1>", lambda e: self.show_edit_task_dialog())

        # Two rows of buttons so nothing gets cut off at small window widths
        btns = ttk.Frame(left)
        btns.grid(row=2, column=0, sticky=tk.EW, pady=5)
        for i in range(3):
            btns.columnconfigure(i, weight=1)
        for i, (text, cmd) in enumerate((("Add Task", self.show_add_task_dialog), ("Edit Task", self.show_edit_task_dialog),
                                         ("Delete Task", self.delete_task), ("Run Now", self.run_task_now),
                                         ("Clear Interrupted", self.clear_interrupted_task),
                                         ("Force Reset", self.force_reset_task))):
            ttk.Button(btns, text=text, command=cmd).grid(row=i // 3, column=i % 3, sticky=tk.EW, padx=2, pady=2)
        self.enable_task_var = tk.BooleanVar()
        ttk.Checkbutton(left, text="Task enabled", variable=self.enable_task_var,
                        command=self.toggle_task_enabled).grid(row=3, column=0, sticky=tk.W, pady=5)

        right = ttk.Frame(main)
        right.grid(row=0, column=1, sticky=tk.NSEW, padx=(5, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        df = ttk.LabelFrame(right, text="Task Details", padding=8)
        df.grid(row=0, column=0, sticky=tk.EW, pady=5)
        self.details_text = scrolledtext.ScrolledText(df, height=10, wrap=tk.WORD)
        self.details_text.pack(fill=tk.BOTH, expand=True)
        lg = ttk.LabelFrame(right, text="Task Logs", padding=8)
        lg.grid(row=1, column=0, sticky=tk.NSEW, pady=5)
        self.task_logs = scrolledtext.ScrolledText(lg, height=10, wrap=tk.WORD)
        self.task_logs.pack(fill=tk.BOTH, expand=True)
        ctrl = ttk.Frame(right)
        ctrl.grid(row=2, column=0, sticky=tk.EW, pady=5)
        self.start_scheduler_btn = ttk.Button(ctrl, text="Start Scheduler", command=self.start_global_scheduler)
        self.start_scheduler_btn.pack(side=tk.LEFT, padx=5)
        self.stop_scheduler_btn = ttk.Button(ctrl, text="Stop Scheduler", command=self.stop_global_scheduler, state=tk.DISABLED)
        self.stop_scheduler_btn.pack(side=tk.LEFT, padx=5)
        self.scheduler_status_label = ttk.Label(ctrl, text="Scheduler: STOPPED", style="Bad.TLabel")
        self.scheduler_status_label.pack(side=tk.LEFT, padx=10)

    def setup_settings_tab(self):
        f = self.make_scrollable(self.settings_tab)
        f.configure(padding=10)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Scripts Directory:").grid(row=0, column=0, sticky=tk.W, pady=5, padx=5)
        self.scripts_dir_var = tk.StringVar(value=str(self.script_dir))
        entry = ttk.Entry(f, textvariable=self.scripts_dir_var)
        entry.grid(row=0, column=1, sticky=tk.EW, pady=5, padx=5)
        entry.bind("<KeyRelease>", lambda e: self.apply_scripts_dir(show_error=False))
        entry.bind("<FocusOut>", lambda e: self.apply_scripts_dir(show_error=True))
        ttk.Button(f, text="Browse", command=self.browse_scripts_dir).grid(row=0, column=2, padx=5)
        self.scripts_dir_status = ttk.Label(f, text="", style="Muted.TLabel")
        self.scripts_dir_status.grid(row=1, column=1, columnspan=2, sticky=tk.W, padx=5)

        dl = ttk.LabelFrame(f, text="Downloads", padding=10)
        dl.grid(row=2, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        ttk.Label(dl, text="Cookies from browser:").grid(row=0, column=0, sticky=tk.W)
        cb = ttk.Combobox(dl, textvariable=self.browser_var, values=BROWSERS, state="readonly", width=12)
        cb.grid(row=0, column=1, sticky=tk.W, padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.schedule_save_settings())
        ttk.Label(dl, text="Cookies file:").grid(row=1, column=0, sticky=tk.W, pady=(6, 0))
        dl.columnconfigure(1, weight=1)
        cf = ttk.Frame(dl)
        cf.grid(row=1, column=1, sticky=tk.EW, padx=6, pady=(6, 0))
        ce = ttk.Entry(cf, textvariable=self.cookie_file_var)
        ce.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ce.bind("<KeyRelease>", lambda e: self.schedule_save_settings())
        ttk.Button(cf, text="Browse", command=self.browse_cookie_file).pack(side=tk.LEFT, padx=(5, 0))
        ttk.Button(cf, text="Clear", command=self.clear_cookie_file).pack(side=tk.LEFT, padx=(5, 0))
        ttk.Button(cf, text="How to export",
                   command=lambda: webbrowser.open(COOKIE_HELP_URL)).pack(side=tk.LEFT, padx=(5, 0))

        ap = ttk.LabelFrame(f, text="Appearance", padding=10)
        ap.grid(row=3, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        ttk.Checkbutton(ap, text="Dark mode", variable=self.dark_mode, command=self.toggle_dark_mode).pack(anchor=tk.W)

        tr = ttk.LabelFrame(f, text="System Tray", padding=10)
        tr.grid(row=4, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        cb_tray = ttk.Checkbutton(tr, text="Minimize to tray on close",
                                  variable=self.tray_var, command=self.toggle_tray)
        cb_tray.pack(anchor=tk.W, pady=2)
        if not PYSTRAY_AVAILABLE:
            cb_tray.state(["disabled"])
            ttk.Label(tr, text="Not available: pip install pystray pillow", style="Muted.TLabel").pack(anchor=tk.W, pady=2)

        info = ttk.LabelFrame(f, text="Files", padding=10)
        info.grid(row=5, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        for line in (f"Settings: {self.settings_file}", f"Tasks: {self.tasks_file}"):
            ttk.Label(info, text=line, wraplength=700, justify=tk.LEFT).pack(anchor=tk.W, pady=1)

        up = ttk.LabelFrame(f, text="Updates", padding=10)
        up.grid(row=6, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        ttk.Checkbutton(up, text="Check for updates automatically", variable=self.check_updates_var,
                        command=self.schedule_save_settings).pack(anchor=tk.W)
        ur = ttk.Frame(up)
        ur.pack(anchor=tk.W, fill=tk.X, pady=(6, 0))
        ttk.Button(ur, text="Check Now", command=lambda: self.check_for_updates(manual=True)).pack(side=tk.LEFT)
        self.update_status_label = ttk.Label(ur, text=f"Current version: {APP_VERSION}", style="Muted.TLabel")
        self.update_status_label.pack(side=tk.LEFT, padx=10)

        about = ttk.LabelFrame(f, text="About", padding=10)
        about.grid(row=7, column=0, columnspan=3, sticky=tk.EW, pady=5, padx=5)
        ttk.Label(about, justify=tk.LEFT, text=(
            f"Tak Playlist Downloader {APP_VERSION}\n"
            "github.com/we34ty/Tak-Playlist-Downloader")).pack(anchor=tk.W)

    # ---------- running scripts ----------
    def script_path(self, name):
        return self.script_dir / f"{name}{self.script_ext}"

    def base_command(self, name):
        path = self.script_path(name)
        if not path.exists():
            return None, f"Script not found: {path}\n\nCheck the Scripts Directory in Settings."
        common = self.script_dir / f"Tak-Common{self.script_ext}"
        if not common.exists():
            return None, f"Required helper not found: {common}"
        if IS_WINDOWS:
            return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path)], None
        return ["/bin/bash", str(path)], None

    def popen(self, cmd):
        kwargs = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                      text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=str(self.script_dir))
        if IS_WINDOWS:
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True  # own process group so Stop can kill yt-dlp/ffmpeg too
        return subprocess.Popen(cmd, **kwargs)

    def validate_sleep(self, value):
        value = value.strip() or "11"
        if not value.isdigit():
            messagebox.showerror("Invalid delay", "The delay must be a whole number of seconds (0 or more).")
            return None
        return value

    def build_command(self, kind):
        if kind == "download":
            url = self.download_url.get().strip()
            if not url:
                messagebox.showerror("Error", "Playlist URL is required")
                return None, None
            if not re.match(r"^https?://", url):
                messagebox.showerror("Error", "The playlist URL must start with http:// or https://")
                return None, None
            output = self.download_output.get().strip()
            sleep = self.validate_sleep(self.download_sleep.get())
            fmt, quality = self.download_format.get(), self.download_quality.get()
        else:
            url = None
            output = self.retry_output.get().strip()
            sleep = self.validate_sleep(self.retry_sleep.get())
            fmt, quality = self.retry_format.get(), self.retry_quality.get()
        if sleep is None:
            return None, None
        if not output:
            messagebox.showerror("Error", "Please choose a folder first")
            return None, None
        cmd, error = self.base_command("Download-Playlist" if kind == "download" else "Retry-Failed")
        if error:
            messagebox.showerror("Error", error)
            return None, None
        if url:
            cmd += ["-p", url]
        cmd += ["-o", output, "-t", sleep, "-f", fmt or "mp3", "-q", quality or "mid", "-b", self.browser_var.get()]
        cmd += self.cookie_args()
        if kind == "download" and self.download_archive.get():
            cmd.append("-a")
        return cmd, output

    def _widgets_for(self, kind):
        if kind == "download":
            return self.download_status, self.download_progress, self.download_progress_label, self.download_btn, self.download_stop_btn
        return self.retry_status, self.retry_progress, self.retry_progress_label, self.retry_btn, self.retry_stop_btn

    def run_script(self, kind):
        self.save_settings()
        cmd, output = self.build_command(kind)
        if not cmd:
            return
        owner = self.claim_dir(output, "Download" if kind == "download" else "Retry")
        if owner:
            messagebox.showwarning("Folder busy", f"'{output}' is already being processed by: {owner}.\n"
                                                  "Wait for it to finish or stop it first.")
            return
        status, bar, label, btn, stop_btn = self._widgets_for(kind)
        btn.config(state=tk.DISABLED)
        stop_btn.config(state=tk.NORMAL)
        status.delete("1.0", tk.END)
        bar.config(maximum=100, value=0)
        label.config(text="Preparing...")
        threading.Thread(target=self.execute_script, args=(kind, cmd, output), daemon=True).start()

    def _append(self, widget, text):
        # Keep scroll position if the user scrolled up to read
        at_end = widget.yview()[1] >= 0.999
        widget.insert(tk.END, text)
        if int(widget.index("end-1c").split(".")[0]) > 5000:
            widget.delete("1.0", "1000.0")
        if at_end:
            widget.see(tk.END)

    def _set_progress(self, kind, current, total):
        _, bar, label, _, _ = self._widgets_for(kind)
        bar.config(maximum=max(total, 1), value=current)
        pct = int(current * 100 / max(total, 1))
        label.config(text=f"Video {current} of {total} ({pct}%)")

    def _set_tool_progress(self, kind, name, pct, mb):
        """Progress of a tool download (yt-dlp, ffmpeg, deno) before the playlist starts."""
        _, bar, label, _, _ = self._widgets_for(kind)
        if pct is not None:
            bar.config(maximum=100, value=pct)
            label.config(text=f"Downloading {name}: {pct}%")
        else:
            label.config(text=f"Downloading {name}: {mb} MB")

    def _set_stage(self, kind, text):
        _, bar, label, _, _ = self._widgets_for(kind)
        bar.config(maximum=100, value=0)
        label.config(text=text)

    def _finish_script(self, kind, message):
        status, bar, label, btn, stop_btn = self._widgets_for(kind)
        self._append(status, message)
        if "[SUCCESS]" in message:
            bar.config(value=bar.cget("maximum"))
            label.config(text="Finished")
        else:
            label.config(text="Stopped" if "[STOPPED]" in message else "Failed")
        btn.config(state=tk.NORMAL)
        stop_btn.config(state=tk.DISABLED)

    def _handle_progress_line(self, kind, clean):
        """Updates the bar for tool-download, stage and video-count lines. Returns False if the
        line should be hidden from the log (intermediate tool-download percentages)."""
        stripped = clean.strip()
        m = TOOL_RE.match(stripped)
        if m:
            pct = int(m.group(2)) if m.group(2) else None
            self.ui(self._set_tool_progress, kind, m.group(1), pct, m.group(3))
            return pct == 100
        m = STAGE_RE.match(stripped)
        if m:
            self.ui(self._set_stage, kind, m.group(1) + "...")
            return True
        m = PROGRESS_RE.search(stripped)
        if m:
            self.ui(self._set_progress, kind, int(m.group(1)), int(m.group(2)))
        return True

    def execute_script(self, kind, cmd, output):
        status = self._widgets_for(kind)[0]
        try:
            proc = self.popen(cmd)
            self.processes[kind] = proc
            for line in proc.stdout:
                clean = strip_ansi_codes(line).replace("\r", "")
                if self._handle_progress_line(kind, clean):
                    self.ui(self._append, status, clean)
            rc = proc.wait()
            if getattr(proc, "_tak_stopped", False):
                msg = "\n[STOPPED]\n"
            elif rc == 0:
                msg = "\n[SUCCESS] Done\n"
            else:
                msg = f"\n[ERROR] Exit code {rc}\n"
        except Exception as e:
            msg = f"\n[ERROR] {e}\n"
        finally:
            self.processes.pop(kind, None)
            self.release_dir(output)
        self.ui(self._finish_script, kind, msg)

    def stop_script(self, kind):
        proc = self.processes.get(kind)
        if proc and proc.poll() is None:
            proc._tak_stopped = True
            threading.Thread(target=kill_process_tree, args=(proc,), daemon=True).start()

    # ---------- settings ----------
    def schedule_save_settings(self):
        if self._loading:
            return
        if self._settings_after_id:
            self.root.after_cancel(self._settings_after_id)
        self._settings_after_id = self.root.after(500, self.save_settings)

    def save_settings(self):
        self._settings_after_id = None
        if self._loading:
            return False
        settings = {
            "download": {"url": self.download_url.get(), "output": self.download_output.get(),
                         "sleep": self.download_sleep.get(), "format": self.download_format.get(),
                         "quality": self.download_quality.get(), "archive": self.download_archive.get()},
            "retry": {"output": self.retry_output.get(), "sleep": self.retry_sleep.get(),
                      "format": self.retry_format.get(), "quality": self.retry_quality.get()},
            "wayback": {"output": self.wayback_output.get()},
            "scripts_dir": str(self.script_dir),
            "current_browse_dir": self.current_browse_dir,
            "dark_mode": self.dark_mode.get(),
            "tray": self.tray_var.get(),
            "browser": self.browser_var.get(),
            "cookie_file": self.cookie_file_var.get().strip(),
            "last_saved": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "check_updates": self.check_updates_var.get(),
            "skipped_version": self.skipped_version,
        }
        try:
            tmp = self.settings_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            os.replace(tmp, self.settings_file)
            return True
        except Exception as e:
            print(f"Failed to save settings: {e}")
            return False

    @staticmethod
    def _set_entry(entry, value):
        entry.delete(0, tk.END)
        entry.insert(0, value or "")

    def load_settings(self):
        s = {}
        if self.settings_file.exists():
            try:
                s = json.loads(self.settings_file.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"Failed to load settings: {e}")
        d, r, w = s.get("download", {}), s.get("retry", {}), s.get("wayback", {})
        self._set_entry(self.download_url, d.get("url", ""))
        self._set_entry(self.download_output, d.get("output", ""))
        self._set_entry(self.download_sleep, d.get("sleep", "") or "11")
        self.download_format.set(d.get("format") if d.get("format") in FORMATS else "mp3")
        self.download_quality.set(d.get("quality") if d.get("quality") in QUALITIES else "mid")
        self.download_archive.set(bool(d.get("archive", False)))
        self._set_entry(self.retry_output, r.get("output", ""))
        self._set_entry(self.retry_sleep, r.get("sleep", "") or "11")
        self.retry_format.set(r.get("format") if r.get("format") in FORMATS else "mp3")
        self.retry_quality.set(r.get("quality") if r.get("quality") in QUALITIES else "mid")
        self._set_entry(self.wayback_output, w.get("output", ""))
        if s.get("browser") in BROWSERS:
            self.browser_var.set(s["browser"])
        self.cookie_file_var.set(s.get("cookie_file", ""))
        saved_dir = s.get("scripts_dir", "")
        if saved_dir and (Path(saved_dir) / f"Download-Playlist{self.script_ext}").exists():
            self.script_dir = Path(saved_dir)
        self.scripts_dir_var.set(str(self.script_dir))
        self.apply_scripts_dir(show_error=False)
        self.current_browse_dir = s.get("current_browse_dir", str(Path.cwd()))
        self.dark_mode.set(bool(s.get("dark_mode", False)))
        self.check_updates_var.set(bool(s.get("check_updates", True)))
        self.skipped_version = s.get("skipped_version", "")
        if "tray" in s:
            self.tray_var.set(bool(s["tray"]) and PYSTRAY_AVAILABLE)
        self.setup_styles()

    def apply_scripts_dir(self, show_error=False):
        path = Path(self.scripts_dir_var.get().strip() or ".")
        if (path / f"Download-Playlist{self.script_ext}").exists():
            self.script_dir = path
            self.scripts_dir_status.config(text="Scripts found", style="Ok.TLabel")
            self.schedule_save_settings()
        else:
            self.scripts_dir_status.config(text=f"Download-Playlist{self.script_ext} not found in this folder",
                                           style="Bad.TLabel")

    def browse_scripts_dir(self):
        folder = filedialog.askdirectory(initialdir=str(self.script_dir))
        if folder:
            self.scripts_dir_var.set(folder)
            self.apply_scripts_dir(show_error=True)

    def browse_cookie_file(self):
        path = filedialog.askopenfilename(title="Cookies file",
                                          filetypes=[("Cookies file", "*.txt"), ("All files", "*.*")])
        if path:
            self.cookie_file_var.set(os.path.normpath(path))
            self.save_settings()

    def clear_cookie_file(self):
        self.cookie_file_var.set("")
        self.save_settings()

    def cookie_args(self):
        path = self.cookie_file_var.get().strip()
        return ["-c", path] if path else []

    def browse_folder(self, entry):
        folder = filedialog.askdirectory(initialdir=entry.get() or self.current_browse_dir)
        if folder:
            self._set_entry(entry, os.path.normpath(folder))
            self.current_browse_dir = folder
            self.schedule_save_settings()

    def browse_folder_dialog(self, string_var, parent=None):
        folder = filedialog.askdirectory(initialdir=string_var.get() or self.current_browse_dir, parent=parent)
        if folder:
            string_var.set(os.path.normpath(folder))
            self.current_browse_dir = folder

    def set_current_path(self, entry):
        self._set_entry(entry, str(Path.cwd()))
        self.current_browse_dir = str(Path.cwd())
        self.schedule_save_settings()

    def load_config_from_folder(self, folder):
        if not folder.strip():
            messagebox.showwarning("No Folder", "Please choose a folder first.")
            return
        config_file = Path(folder) / self.tak_data_dir / "download_config.json"
        if not config_file.exists():
            messagebox.showwarning("Not Found", f"No saved settings in:\n{config_file.parent}\n\nRun a download first.")
            return
        try:
            cfg = json.loads(config_file.read_text(encoding="utf-8-sig"))
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load settings: {e}")
            return
        if cfg.get("PlaylistUrl"):
            self._set_entry(self.download_url, cfg["PlaylistUrl"])
        if cfg.get("Format") in FORMATS:
            self.download_format.set(cfg["Format"]); self.retry_format.set(cfg["Format"])
        if cfg.get("Quality") in QUALITIES:
            self.download_quality.set(cfg["Quality"]); self.retry_quality.set(cfg["Quality"])
        if cfg.get("SleepInterval") is not None:
            self._set_entry(self.download_sleep, str(cfg["SleepInterval"]))
            self._set_entry(self.retry_sleep, str(cfg["SleepInterval"]))
        if "EnableArchive" in cfg:
            self.download_archive.set(bool(cfg["EnableArchive"]))
        if cfg.get("Browser") in BROWSERS:
            self.browser_var.set(cfg["Browser"])
        for entry in (self.download_output, self.retry_output, self.wayback_output):
            self._set_entry(entry, folder)
        self.save_settings()
        messagebox.showinfo("Loaded", f"Settings loaded from:\n{config_file}")

    # ---------- Archive Check tab ----------
    ARCHIVE_LABELS = {"found": "Found", "onyoutube": "Still on YouTube", "metaonly": "Metadata only",
                      "notfound": "Not archived", "error": "Error"}

    def query_archive_aggregator(self, video_id, timeout=45):
        """Returns {"status": found|onyoutube|metaonly|notfound|error, "links": [(kind, source, url)], "error"}.
        Only full videos and audio-only streams count; metadata pages, thumbnails and video-only
        streams are ignored. The service does not return titles."""
        result = {"status": "error", "links": [], "error": ""}
        try:
            req = urllib.request.Request(f"https://findyoutubevideo.thetechrobo.ca/api/v5/{video_id}",
                                         headers={"User-Agent": "TakPlaylistDownloader/1.2"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            result["error"] = str(e)
            return result
        if data.get("status") == "bad.id":
            result.update(status="notfound", error="invalid video id")
            return result
        video, audio, seen = [], [], set()
        on_youtube = meta = False
        for key in data.get("keys") or []:
            if not key.get("archived"):
                continue
            if key.get("classname") == "YouTube":
                on_youtube = True
                continue
            source = key.get("name") or "unknown"
            for link in key.get("available") or []:
                url = link.get("url") or ""
                if not re.match(r"^https?://\S+$", url) or url in seen:
                    continue
                seen.add(url)
                contains = link.get("contains") or {}
                if contains.get("video"):
                    video.append(("video", source, url))
                elif contains.get("standalone_audio"):
                    audio.append(("audio", source, url))
                else:
                    meta = True
        result["links"] = video + audio
        if result["links"]:
            result["status"] = "found"
        elif on_youtube:
            result["status"] = "onyoutube"
        elif meta or (data.get("verdict") or {}).get("metaonly"):
            result["status"] = "metaonly"
        else:
            result["status"] = "notfound"
        return result

    def get_video_ids_from_file(self, filename):
        folder = self.wayback_output.get().strip()
        if not folder:
            messagebox.showerror("Error", "Please choose a folder first")
            return []
        path = Path(folder) / self.tak_data_dir / filename
        if not path.exists():
            messagebox.showwarning("Not Found", f"File not found:\n{path}")
            return []
        try:
            ids = [l.strip() for l in path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if l.strip()]
            return list(dict.fromkeys(ids))
        except Exception as e:
            messagebox.showerror("Error", f"Failed to read file: {e}")
            return []

    def run_wayback_check(self):
        filename = "failed_ids.txt" if self.wayback_source.get() == "failed" else "permanently_failed_ids.txt"
        ids = self.get_video_ids_from_file(filename)
        if not ids:
            if ids == [] and (Path(self.wayback_output.get().strip() or ".") / self.tak_data_dir / filename).exists():
                messagebox.showinfo("Nothing to check", f"{filename} is empty.")
            return
        self.clear_wayback()
        self.wayback_generation += 1
        gen = self.wayback_generation
        self.wayback_running = True
        self.wayback_check_btn.config(state=tk.DISABLED)
        self.wayback_progress.config(maximum=len(ids), value=0)
        threading.Thread(target=self._wayback_worker, args=(ids, gen), daemon=True).start()

    def _wayback_worker(self, ids, gen):
        counts = dict.fromkeys(self.ARCHIVE_LABELS, 0)
        total = len(ids)
        checked = 0
        for i, vid in enumerate(ids):
            if not self.wayback_running or gen != self.wayback_generation:
                break
            self.ui(self._append, self.wayback_results, f"[{i + 1}/{total}] {vid}\n")
            info = self.query_archive_aggregator(vid)
            status = info["status"]
            counts[status] += 1
            checked += 1
            self.wayback_records.append({"id": vid, "status": status, "links": list(info["links"]),
                                         "error": info["error"]})
            if status == "found":
                n_video = sum(1 for k, _, _ in info["links"] if k == "video")
                n_audio = len(info["links"]) - n_video
                parts = ([f"{n_video} video"] if n_video else []) + ([f"{n_audio} audio"] if n_audio else [])
                summary = ", ".join(parts)
                url = info["links"][0][2]
                sources = ", ".join(dict.fromkeys(s for _, s, _ in info["links"]))
                self.ui(self._append, self.wayback_results, f"    {summary} ({sources})\n")
            elif status == "onyoutube":
                summary, url = "", f"https://www.youtube.com/watch?v={vid}"
            else:
                summary, url = "", f"https://web.archive.org/web/*/https://www.youtube.com/watch?v={vid}"
                if status == "error":
                    self.ui(self._append, self.wayback_results, f"    Error: {info['error']}\n")
            row = (self.ARCHIVE_LABELS[status], vid, summary, url)
            self.ui(lambda r=row: self.wayback_tree.insert("", tk.END, values=r))
            self.ui(self.wayback_progress.config, {"value": i + 1})
            time_module.sleep(1.0)
        if gen == self.wayback_generation:
            summary = "  ".join(f"{self.ARCHIVE_LABELS[k]}: {v}" for k, v in counts.items())
            self.ui(self._append, self.wayback_results, f"\nChecked: {checked} of {total}  {summary}\n")
            self.ui(self.wayback_check_btn.config, {"state": tk.NORMAL})
            self.wayback_running = False

    def stop_wayback_check(self):
        self.wayback_running = False
        self.wayback_generation += 1
        self.wayback_check_btn.config(state=tk.NORMAL)

    def clear_wayback(self):
        self.wayback_records = []
        self.wayback_tree.delete(*self.wayback_tree.get_children())
        self.wayback_results.delete("1.0", tk.END)
        self.wayback_progress.config(value=0)

    def export_wayback_results(self):
        records = list(self.wayback_records)
        if not records:
            messagebox.showinfo("Nothing to export", "Run 'Check Archives' first.")
            return
        folder = self.wayback_output.get().strip()
        initial_dir = Path(folder) / self.tak_data_dir if folder and (Path(folder) / self.tak_data_dir).is_dir() else (folder or None)
        path = filedialog.asksaveasfilename(title="Export archive check results", defaultextension=".txt",
                                            initialdir=str(initial_dir) if initial_dir else None,
                                            initialfile="archive_check_results.txt",
                                            filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        counts = {k: sum(1 for r in records if r["status"] == k) for k in self.ARCHIVE_LABELS}
        lines = ["Tak Playlist Downloader - Archive Check",
                 f"Date: {datetime.now():%Y-%m-%d %H:%M:%S}",
                 f"Folder: {folder}",
                 f"Checked: {len(records)}  " + "  ".join(f"{self.ARCHIVE_LABELS[k]}: {v}" for k, v in counts.items()),
                 ""]
        for r in records:
            line = f"{r['id']}  {self.ARCHIVE_LABELS[r['status']].upper()}"
            if r["status"] == "error" and r["error"]:
                line += f" ({r['error']})"
            lines.append(line)
            lines += [f"    {kind} ({source}): {url}" for kind, source, url in r["links"]]
        try:
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
            messagebox.showinfo("Exported", f"Saved {len(records)} results to:\n{path}")
        except Exception as e:
            messagebox.showerror("Error", f"Could not write the file: {e}")

    def copy_wayback_links(self):
        urls = [url for r in self.wayback_records for _, _, url in r["links"]]
        if urls:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(urls))
            messagebox.showinfo("Copied", f"Copied {len(urls)} links")
        else:
            messagebox.showinfo("No Links", "No archived copies found")

    def open_wayback_url(self, event):
        item = self.wayback_tree.identify_row(event.y)
        if item:
            values = self.wayback_tree.item(item, "values")
            if len(values) > 3 and values[3]:
                webbrowser.open(values[3])

    # ---------- scheduler: task list ----------
    def selected_task(self):
        sel = self.task_listbox.curselection()
        if not sel:
            return None
        return self.tasks.get(self.display_to_task_id.get(sel[0]))

    def update_task_list(self):
        if not hasattr(self, "task_listbox"):
            return
        selected = self.selected_task()
        self.task_listbox.delete(0, tk.END)
        self.display_to_task_id = {}
        for idx, (task_id, task) in enumerate(self.tasks.items()):
            if task.running:
                status, color = "RUNNING", self.task_colors.get("running")
            elif task.interrupted:
                status, color = "INTERRUPTED", self.task_colors.get("interrupted")
            elif task.enabled:
                status, color = "ENABLED", self.task_colors.get("enabled")
            else:
                status, color = "DISABLED", self.task_colors.get("disabled")
            name = task.name if len(task.name) <= 40 else task.name[:39] + "…"
            self.task_listbox.insert(tk.END, f" {status:<12} {name}")
            self.task_listbox.itemconfig(idx, fg=color, selectforeground=self.palette()["select_fg"])
            self.display_to_task_id[idx] = task_id
            if selected is task:
                self.task_listbox.selection_set(idx)
        if selected is not None:
            self.show_task_details(selected)

    def on_task_select(self, event=None):
        task = self.selected_task()
        if task:
            self.show_task_details(task)

    def show_task_details(self, task):
        lines = [f"Name: {task.name}", f"Playlist URL: {task.playlist_url}", f"Output Directory: {task.output_dir}",
                 f"Schedule: every {task.interval} {task.schedule_type}"]
        if task.enable_specific_time:
            lines.append(f"Specific time: {task.specific_hour}:{task.specific_minute}")
        if task.enable_time_window:
            lines.append(f"Time window: {task.start_hour}:{task.start_minute} - {task.end_hour}:{task.end_minute}")
        lines += [f"Format: {task.format}   Quality: {task.quality}   Delay: {task.sleep}s",
                  f"Archive recovery: {'Yes' if task.enable_archive else 'No'}",
                  f"Enabled: {'Yes' if task.enabled else 'No'}",
                  f"Last completed run: {task.last_run or 'Never'}"]
        if self.scheduler_running and task.enabled and not task.running:
            lines.append(f"Next run: {task.next_run_time().strftime('%Y-%m-%d %H:%M')}")
        if task.running:
            lines.append("\nCurrently running...")
        elif task.interrupted:
            rem = task.remaining_downloads if task.remaining_downloads is not None else "?"
            lines.append(f"\nInterrupted ({rem} remaining)")
        self.details_text.delete("1.0", tk.END)
        self.details_text.insert("1.0", "\n".join(lines))
        self.enable_task_var.set(task.enabled)

    def add_task_log(self, task_id, message):
        entry = f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n"
        self.ui(self._append, self.task_logs, entry)

    def toggle_task_enabled(self):
        task = self.selected_task()
        if not task:
            return
        task.enabled = self.enable_task_var.get()
        self.save_tasks(force=True)
        with self.scheduler_lock:
            self._cancel_task_timers(task.id)
            if self.scheduler_running and task.enabled:
                self._schedule_task(task)
        self.update_task_list()

    def delete_task(self):
        task = self.selected_task()
        if not task:
            return
        if task.running:
            messagebox.showwarning("Task Running", f"'{task.name}' is running. Wait for it to finish first.")
            return
        if messagebox.askyesno("Confirm Delete", f"Delete task '{task.name}'?"):
            with self.scheduler_lock:
                self._cancel_task_timers(task.id)
                del self.tasks[task.id]
            self.save_tasks(force=True)
            self.update_task_list()
            self.details_text.delete("1.0", tk.END)

    def run_task_now(self):
        task = self.selected_task()
        if not task:
            return
        if task.running:
            messagebox.showwarning("Task Running", f"'{task.name}' is already running!")
            return
        if messagebox.askyesno("Run Now", f"Run '{task.name}' now?"):
            self.add_task_log(task.id, f"MANUAL RUN: {task.name}")
            self._start_task(task, manual=True)

    def clear_interrupted_task(self):
        task = self.selected_task()
        if not task:
            return
        if not task.interrupted:
            messagebox.showinfo("No Interruption", f"'{task.name}' is not in an interrupted state.")
            return
        task.interrupted = False
        self.save_tasks(force=True)
        self.add_task_log(task.id, f"CLEARED: {task.name} - will resume on the next run")
        self.update_task_list()

    def force_reset_task(self):
        task = self.selected_task()
        if not task or task.running:
            return
        if messagebox.askyesno("Force Reset", f"Reset '{task.name}'? It will run on the next scheduler check.",
                               icon="warning"):
            task.interrupted = False
            task.remaining_downloads = None
            task.last_completion_time = None
            task.last_run = None
            self.save_tasks(force=True)
            with self.scheduler_lock:
                self._cancel_task_timers(task.id)
                if self.scheduler_running and task.enabled:
                    self._schedule_task(task)
            self.add_task_log(task.id, f"RESET: {task.name}")
            self.update_task_list()

    # ---------- scheduler: engine ----------
    def _cancel_task_timers(self, task_id):
        with self.scheduler_lock:
            keep = []
            for timer in self.scheduled_timers:
                if timer.task_id == task_id:
                    timer.cancel()
                else:
                    keep.append(timer)
            self.scheduled_timers = keep

    def _stop_timers(self):
        with self.scheduler_lock:
            for timer in self.scheduled_timers:
                timer.cancel()
            self.scheduled_timers = []

    def _schedule_task(self, task, at=None):
        """Arm a single timer for the task. Never runs anything synchronously."""
        with self.scheduler_lock:
            if not self.scheduler_running or not task.enabled:
                return
            self._cancel_task_timers(task.id)
            now = datetime.now()
            at = at or task.next_run_time(now)
            delay = max(0.0, (at - now).total_seconds())
            timer = threading.Timer(delay, self._on_timer, args=(task.id,))
            timer.daemon = True
            timer.task_id = task.id
            self.scheduled_timers.append(timer)
            timer.start()
        if delay < 60:
            when = f"in {int(delay)} s"
        elif delay < 3600:
            when = f"in {int(delay / 60)} min"
        else:
            when = at.strftime("at %Y-%m-%d %H:%M")
        self.add_task_log(task.id, f"SCHEDULED: {task.name} {when}")

    def _on_timer(self, task_id):
        task = self.tasks.get(task_id)
        if not task or not self.scheduler_running or not task.enabled:
            return
        if task.running:
            self.add_task_log(task.id, f"SKIP: {task.name} - already running, checking again in 5 min")
            self._schedule_task(task, at=datetime.now() + timedelta(minutes=5))
            return
        if not task.is_within_time_window():
            # Wait for the window to open instead of re-checking in a tight loop
            self.add_task_log(task.id, f"WAIT: {task.name} - outside time window")
            self._schedule_task(task, at=task.next_window_start(datetime.now()))
            return
        self._start_task(task, manual=False)

    def _start_task(self, task, manual):
        with self.scheduler_lock:
            if task.running:
                return
            owner = self.claim_dir(task.output_dir, f"task '{task.name}'")
            if owner:
                self.add_task_log(task.id, f"SKIP: {task.name} - folder busy ({owner}), checking again in 5 min")
                if not manual:
                    self._schedule_task(task, at=datetime.now() + timedelta(minutes=5))
                return
            task.running = True
        task.last_start_time = datetime.now().isoformat()
        if task.interrupted:
            self.add_task_log(task.id, f"RESUME: {task.name}")
            task.interrupted = False
        else:
            self.add_task_log(task.id, f"START: {task.name}")
        self.save_tasks(force=True)
        self.ui(self.update_task_list)
        threading.Thread(target=self._run_task, args=(task, manual), daemon=True).start()

    def build_task_command(self, task):
        cmd, error = self.base_command("Download-Playlist")
        if error:
            return None, error
        cmd += ["-p", task.playlist_url, "-o", task.output_dir, "-t", str(safe_int(task.sleep, 11)),
                "-f", task.format, "-q", task.quality, "-b", self.browser_var.get()]
        cmd += self.cookie_args()
        if task.enable_archive:
            cmd.append("-a")
        return cmd, None

    def _run_task(self, task, manual):
        success = False
        try:
            cmd, error = self.build_task_command(task)
            if error:
                self.add_task_log(task.id, f"ERROR: {task.name} - {error}")
                task.interrupted = True
                return
            task.process = self.popen(cmd)
            for line in task.process.stdout:
                clean = strip_ansi_codes(line).strip()
                if not clean:
                    continue
                tool = TOOL_RE.match(clean)
                if tool and tool.group(2) != "100":
                    continue  # keep tool-download percentages out of the task log
                self.add_task_log(task.id, clean)
                m = PROGRESS_RE.search(clean)
                if m:
                    task.remaining_downloads = int(m.group(2)) - int(m.group(1))
                    self.save_tasks()  # throttled
            rc = task.process.wait()
            if rc == 0:
                success = True
                task.last_completion_time = datetime.now().isoformat()
                task.last_run = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task.remaining_downloads = None
                task.interrupted = False
                self.add_task_log(task.id, f"COMPLETE: {task.name}")
            else:
                task.interrupted = True
                self.add_task_log(task.id, f"INTERRUPTED: {task.name} (exit code {rc})")
        except Exception as e:
            task.interrupted = True
            self.add_task_log(task.id, f"ERROR: {task.name} - {e}")
        finally:
            task.process = None
            task.running = False
            self.release_dir(task.output_dir)
            self.save_tasks(force=True)
            if self.scheduler_running and task.enabled:
                if success or manual:
                    self._schedule_task(task)
                else:
                    # Failed scheduled run: try again in 30 minutes rather than waiting a full interval
                    self._schedule_task(task, at=datetime.now() + timedelta(minutes=30))
            self.ui(self.update_task_list)

    def start_global_scheduler(self):
        with self.scheduler_lock:
            self._stop_timers()
            self.scheduler_running = True
            for task in self.tasks.values():
                if task.enabled and not task.running:
                    self._schedule_task(task)
        self.scheduler_status_label.config(text="Scheduler: RUNNING", style="Ok.TLabel")
        self.start_scheduler_btn.config(state=tk.DISABLED)
        self.stop_scheduler_btn.config(state=tk.NORMAL)
        self.update_task_list()

    def stop_global_scheduler(self):
        with self.scheduler_lock:
            self.scheduler_running = False
            self._stop_timers()
        self.scheduler_status_label.config(text="Scheduler: STOPPED (running tasks finish)", style="Bad.TLabel")
        self.start_scheduler_btn.config(state=tk.NORMAL)
        self.stop_scheduler_btn.config(state=tk.DISABLED)
        self.update_task_list()

    def check_and_start_scheduler(self):
        if any(t.enabled for t in self.tasks.values()):
            self.start_global_scheduler()

    def save_tasks(self, force=False):
        now = time_module.monotonic()
        if not force and now - self._last_task_save < 15:
            return True
        self._last_task_save = now
        with self.tasks_file_lock:
            try:
                data = [t.to_dict() for t in list(self.tasks.values())]
                tmp = self.tasks_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
                os.replace(tmp, self.tasks_file)
                return True
            except Exception as e:
                print(f"Failed to save tasks: {e}")
                return False

    def load_tasks(self):
        self.tasks = {}
        if self.tasks_file.exists():
            try:
                for d in json.loads(self.tasks_file.read_text(encoding="utf-8")):
                    task = ScheduledTask.from_dict(d)
                    self.tasks[task.id] = task
            except Exception as e:
                print(f"Failed to load tasks: {e}")
        self.update_task_list()

    # ---------- task dialog ----------
    def add_current_to_scheduler(self):
        if not self.download_url.get().strip():
            messagebox.showerror("Error", "Please enter a playlist URL first")
            return
        self.show_add_task_dialog(populate_from_current=True)

    def show_edit_task_dialog(self):
        task = self.selected_task()
        if task:
            self.show_add_task_dialog(edit_task=task)

    def generate_task_name(self):
        m = re.search(r"list=([\w-]+)", self.download_url.get())
        return f"Playlist_{m.group(1)[:16]}" if m else f"Task_{datetime.now():%Y%m%d_%H%M%S}"

    def show_add_task_dialog(self, populate_from_current=False, edit_task=None):
        if edit_task and edit_task.running:
            messagebox.showwarning("Task Running", "This task is running. Edit it after it finishes.")
            return
        c = self.palette()
        dialog = tk.Toplevel(self.root)
        dialog.title("Edit Scheduled Task" if edit_task else "Add Scheduled Task")
        dialog.configure(bg=c["bg"])
        dialog.transient(self.root)
        scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        w, h = int(560 * scale), min(int(640 * scale), self.root.winfo_screenheight() - 80)
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - h) // 3)
        dialog.geometry(f"{w}x{h}+{x}+{y}")
        dialog.minsize(int(460 * scale), int(360 * scale))

        body = ttk.Frame(dialog)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        frame = self.make_scrollable(body)
        frame.configure(padding=10)
        frame.columnconfigure(1, weight=1)

        src = edit_task
        v = {
            "name": tk.StringVar(value=src.name if src else (self.generate_task_name() if populate_from_current else "")),
            "url": tk.StringVar(value=src.playlist_url if src else (self.download_url.get().strip() if populate_from_current else "")),
            "out": tk.StringVar(value=src.output_dir if src else (self.download_output.get().strip() if populate_from_current else "")),
            "type": tk.StringVar(value=src.schedule_type if src else "days"),
            "interval": tk.StringVar(value=str(src.interval) if src else "1"),
            "window": tk.BooleanVar(value=src.enable_time_window if src else False),
            "sh": tk.StringVar(value=src.start_hour if src else "14"), "sm": tk.StringVar(value=src.start_minute if src else "00"),
            "eh": tk.StringVar(value=src.end_hour if src else "18"), "em": tk.StringVar(value=src.end_minute if src else "00"),
            "specific": tk.BooleanVar(value=src.enable_specific_time if src else False),
            "ph": tk.StringVar(value=src.specific_hour if src else "05"), "pm": tk.StringVar(value=src.specific_minute if src else "00"),
            "format": tk.StringVar(value=src.format if src else (self.download_format.get() if populate_from_current else "mp3")),
            "quality": tk.StringVar(value=src.quality if src else (self.download_quality.get() if populate_from_current else "mid")),
            "archive": tk.BooleanVar(value=src.enable_archive if src else (self.download_archive.get() if populate_from_current else False)),
            "sleep": tk.StringVar(value=str(src.sleep) if src else (self.download_sleep.get().strip() or "11")),
        }

        def row_entry(r, label, var):
            ttk.Label(frame, text=label).grid(row=r, column=0, sticky=tk.W, padx=(0, 8), pady=4)
            ttk.Entry(frame, textvariable=var).grid(row=r, column=1, sticky=tk.EW, pady=4)

        row_entry(0, "Task Name:", v["name"])
        row_entry(1, "Playlist URL:", v["url"])
        ttk.Label(frame, text="Output Directory:").grid(row=2, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        of = ttk.Frame(frame)
        of.grid(row=2, column=1, sticky=tk.EW, pady=4)
        ttk.Entry(of, textvariable=v["out"]).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(of, text="Browse", command=lambda: self.browse_folder_dialog(v["out"], dialog)).pack(side=tk.RIGHT, padx=(5, 0))

        hours = [f"{i:02d}" for i in range(24)]
        minutes = [f"{i:02d}" for i in range(0, 60, 5)]

        def time_picker(parent, hvar, mvar):
            ttk.Combobox(parent, textvariable=hvar, values=hours, width=4, state="readonly").pack(side=tk.LEFT)
            ttk.Label(parent, text=":").pack(side=tk.LEFT, padx=2)
            ttk.Combobox(parent, textvariable=mvar, values=minutes, width=4).pack(side=tk.LEFT)

        sf = ttk.LabelFrame(frame, text="Schedule", padding=10)
        sf.grid(row=3, column=0, columnspan=2, sticky=tk.EW, pady=8)
        ttk.Label(sf, text="Every").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(sf, textvariable=v["interval"], width=6).grid(row=0, column=1, sticky=tk.W, padx=5)
        ttk.Combobox(sf, textvariable=v["type"], values=SCHEDULE_TYPES, width=10, state="readonly").grid(row=0, column=2, sticky=tk.W)
        ttk.Checkbutton(sf, text="Only run inside a time window", variable=v["window"]).grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=(8, 2))
        tw = ttk.Frame(sf)
        tw.grid(row=2, column=0, columnspan=3, sticky=tk.W, padx=20)
        ttk.Label(tw, text="From").pack(side=tk.LEFT, padx=(0, 5))
        time_picker(tw, v["sh"], v["sm"])
        ttk.Label(tw, text="to").pack(side=tk.LEFT, padx=5)
        time_picker(tw, v["eh"], v["em"])
        ttk.Checkbutton(sf, text="Run at a specific time of day", variable=v["specific"]).grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(8, 2))
        st = ttk.Frame(sf)
        st.grid(row=4, column=0, columnspan=3, sticky=tk.W, padx=20)
        ttk.Label(st, text="At").pack(side=tk.LEFT, padx=(0, 5))
        time_picker(st, v["ph"], v["pm"])

        opt = ttk.LabelFrame(frame, text="Download Options", padding=10)
        opt.grid(row=4, column=0, columnspan=2, sticky=tk.EW, pady=8)
        ttk.Label(opt, text="Format:").grid(row=0, column=0, sticky=tk.W)
        ttk.Combobox(opt, textvariable=v["format"], values=FORMATS, width=8, state="readonly").grid(row=0, column=1, sticky=tk.W, padx=(5, 15))
        ttk.Label(opt, text="Quality:").grid(row=0, column=2, sticky=tk.W)
        ttk.Combobox(opt, textvariable=v["quality"], values=QUALITIES, width=8, state="readonly").grid(row=0, column=3, sticky=tk.W, padx=5)
        ttk.Label(opt, text="Delay (s):").grid(row=1, column=0, sticky=tk.W, pady=(6, 0))
        ttk.Entry(opt, textvariable=v["sleep"], width=8).grid(row=1, column=1, sticky=tk.W, padx=(5, 15), pady=(6, 0))
        ttk.Checkbutton(opt, text="Enable archive recovery", variable=v["archive"]).grid(row=2, column=0, columnspan=4, sticky=tk.W, pady=(6, 0))

        def save_task():
            name, url, out = v["name"].get().strip(), v["url"].get().strip(), v["out"].get().strip()
            if not name or not url or not out:
                messagebox.showerror("Error", "Task name, playlist URL and output directory are required", parent=dialog)
                return
            if not re.match(r"^https?://", url):
                messagebox.showerror("Error", "The playlist URL must start with http:// or https://", parent=dialog)
                return
            interval = safe_int(v["interval"].get(), 0)
            sleep = safe_int(v["sleep"].get(), -1)
            if interval <= 0:
                messagebox.showerror("Error", "Interval must be a positive whole number", parent=dialog)
                return
            if sleep < 0:
                messagebox.showerror("Error", "Delay must be a whole number of seconds (0 or more)", parent=dialog)
                return
            for key in ("sm", "em", "pm"):
                mm = safe_int(v[key].get(), -1)
                if not 0 <= mm <= 59:
                    messagebox.showerror("Error", "Minutes must be between 00 and 59", parent=dialog)
                    return
                v[key].set(f"{mm:02d}")
            task_id = edit_task.id if edit_task else str(uuid.uuid4())
            task = ScheduledTask(task_id, name, url, out, v["type"].get(), interval, v["window"].get(),
                                 v["sh"].get(), v["sm"].get(), v["eh"].get(), v["em"].get(), v["specific"].get(),
                                 v["ph"].get(), v["pm"].get(), v["format"].get(), v["quality"].get(),
                                 v["archive"].get(), edit_task.enabled if edit_task else True, sleep)
            if edit_task:
                task.last_run = edit_task.last_run
                task.last_completion_time = edit_task.last_completion_time
                task.last_start_time = edit_task.last_start_time
                task.remaining_downloads = edit_task.remaining_downloads
                task.interrupted = edit_task.interrupted
            with self.scheduler_lock:
                self._cancel_task_timers(task_id)
                self.tasks[task_id] = task
                if self.scheduler_running and task.enabled:
                    self._schedule_task(task)
            self.save_tasks(force=True)
            self.update_task_list()
            dialog.destroy()

        # Buttons live outside the scroll area so they are always visible
        bf = ttk.Frame(dialog, padding=(10, 8))
        bf.pack(side=tk.BOTTOM, fill=tk.X, before=body)
        ttk.Button(bf, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT, padx=5)
        ttk.Button(bf, text="Save Task", command=save_task).pack(side=tk.RIGHT, padx=5)
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.wait_visibility()
        dialog.grab_set()


    # ---------- updates ----------
    def auto_check_for_updates(self, first=False):
        if self.check_updates_var.get():
            due = first or self.last_update_check is None or \
                datetime.now() - self.last_update_check >= UPDATE_CHECK_INTERVAL
            if due:
                self.check_for_updates(manual=False)
        # The app can live in the tray for weeks; look again hourly, but only call GitHub once a day
        self.root.after(3600 * 1000, self.auto_check_for_updates)

    def check_for_updates(self, manual=False):
        if manual:
            self.update_status_label.config(text="Checking...", style="Muted.TLabel")
        threading.Thread(target=self._update_worker, args=(manual,), daemon=True).start()

    def _update_worker(self, manual):
        try:
            info, error = fetch_latest_release(), None
        except Exception as e:
            info, error = None, str(e)
        self.ui(self._on_update_result, info, error, manual)

    def _on_update_result(self, info, error, manual):
        if self.updating:
            return
        if error or not info or not info["version"]:
            msg = error or "no published release found"
            self.update_status_label.config(text=f"Update check failed: {msg}", style="Bad.TLabel")
            if manual:
                messagebox.showwarning("Check for updates", f"Could not check for updates:\n{msg}")
            return
        self.last_update_check = datetime.now()
        self.latest_release = info
        self.update_available = parse_version(info["version"]) > parse_version(APP_VERSION)
        self._refresh_tray_menu()
        if not self.update_available:
            self.update_status_label.config(text=f"Up to date ({APP_VERSION})", style="Ok.TLabel")
            self.hide_update_banner()
            if manual:
                messagebox.showinfo("Check for updates", f"You have the latest version ({APP_VERSION}).")
            return
        self.update_status_label.config(text=f"Version {info['version']} is available", style="Ok.TLabel")
        quiet = info["version"] in (self.skipped_version, self.dismissed_version)
        if manual or not quiet:
            self.show_update_banner(info)
            self.notify_tray("Update available",
                             f"Tak Playlist Downloader {info['version']} is available (you have {APP_VERSION}).")

    def show_update_banner(self, info):
        self.update_banner_label.config(
            text=f"Tak Playlist Downloader {info['version']} is available - you have {APP_VERSION}.")
        if not self.update_banner.winfo_manager():
            self.update_banner.pack(fill=tk.X, pady=(0, 5), before=self.notebook)

    def hide_update_banner(self):
        if self.latest_release:
            self.dismissed_version = self.latest_release["version"]  # don't re-show this session
        self.update_banner.pack_forget()

    def skip_update(self):
        if self.latest_release:
            self.skipped_version = self.latest_release["version"]
        self.hide_update_banner()
        self.save_settings()

    def open_release_page(self):
        webbrowser.open(self.latest_release["url"] if self.latest_release else RELEASES_PAGE)

    def show_release_notes(self):
        info = self.latest_release
        if not info:
            return
        notes = info["notes"] or "No release notes."
        if len(notes) > 1500:
            notes = notes[:1500] + "\n..."
        if messagebox.askyesno(f"What's new in {info['version']}", f"{notes}\n\nInstall it now?"):
            self.install_update()

    def notify_tray(self, title, message):
        """System notification, only while hidden in the tray (the bar covers the visible window)."""
        if not (self.minimized_to_tray and self.tray_icon is not None and self.tray_running):
            return
        try:
            self.tray_icon.notify(message, title)
        except Exception:
            pass  # not supported by every pystray backend (some Linux desktops)

    def _refresh_tray_menu(self):
        if self.tray_icon is not None:
            try:
                self.tray_icon.update_menu()
            except Exception:
                pass

    def _update_asset(self):
        """(asset_name, asset, None), or (None, None, reason) when this copy can't update itself."""
        if not getattr(sys, "frozen", False):
            return None, None, "you're running from source - use git pull or download the new source"
        name = UPDATE_ASSETS.get(platform.system())
        if not name:
            return None, None, f"there is no {platform.system()} build"
        asset = (self.latest_release or {}).get("assets", {}).get(name)
        if not asset or not asset.get("url"):
            return None, None, f"{name} isn't attached to this release"
        return name, asset, None

    def _update_file_map(self):
        """Name inside the release archive -> file name in the program folder."""
        exe = "Tak-Playlist-Downloader.exe" if IS_WINDOWS else "Tak-Playlist-Downloader"
        m = {exe: os.path.basename(sys.executable)}   # respects a renamed .exe
        for s in UPDATE_SCRIPTS:
            m[s + self.script_ext] = s + self.script_ext
        return m

    def _is_busy(self):
        return (any(p.poll() is None for p in self.processes.values())
                or any(t.running for t in self.tasks.values())
                or self.wayback_running)

    def _set_update_buttons(self, enabled):
        for b in getattr(self, "update_buttons", []):
            b.state(["!disabled"] if enabled else ["disabled"])

    def _set_banner_text(self, text):
        self.update_banner_label.config(text=text)

    def install_update(self):
        info = self.latest_release
        if not info or self.updating:
            return
        asset_name, asset, problem = self._update_asset()
        if problem:
            if messagebox.askyesno("Update", f"Can't update automatically: {problem}.\n\n"
                                             "Open the download page instead?"):
                self.open_release_page()
            return
        if self._is_busy():
            messagebox.showinfo("Update", "Wait for running downloads, retries, archive checks and "
                                          "scheduled tasks to finish, then try again.")
            return
        if not messagebox.askyesno("Update", f"Download and install version {info['version']}?\n\n"
                                             "The program will restart. Settings, scheduled tasks and "
                                             "downloaded files are kept."):
            return
        self.updating = True
        self._set_update_buttons(False)
        self.show_update_banner(info)
        self._set_banner_text(f"Downloading {info['version']}...")
        threading.Thread(target=self._install_worker, args=(info, asset_name, asset), daemon=True).start()

    def _install_worker(self, info, asset_name, asset):
        tmp_dir = tempfile.mkdtemp(prefix="tak-update-")
        try:
            archive = os.path.join(tmp_dir, asset_name)
            last = [-1]

            def progress(done, total):
                total = total or asset.get("size") or 0
                pct = int(done * 100 / total) if total else 0
                if pct != last[0]:
                    last[0] = pct
                    self.ui(self._set_banner_text,
                            f"Downloading {info['version']}... {pct}% ({done / 1048576:.1f} MB)")

            size, sha = download_file(asset["url"], archive, progress)
            if asset.get("size") and size != asset["size"]:
                raise RuntimeError(f"download incomplete ({size} of {asset['size']} bytes)")
            digest = asset.get("digest", "")
            if digest.startswith("sha256:") and digest[7:].lower() != sha:
                raise RuntimeError("checksum mismatch - the download is corrupted")
            mapping = self._update_file_map()
            found = read_update_members(archive, set(mapping))
            missing = [n for n in mapping if n not in found]
            if missing:
                raise RuntimeError("the release archive is missing " + ", ".join(missing))
            self.ui(self._finish_install, info, found)
        except Exception as e:
            self.ui(self._install_failed, str(e))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _finish_install(self, info, found):
        if self._is_busy():   # a scheduled task may have started while downloading
            self._install_failed("a download started in the meantime - try again when it finishes")
            return
        self._set_banner_text(f"Installing {info['version']}...")
        try:
            self._replace_files(found)
        except Exception as e:
            self._install_failed(f"could not replace the program files: {e}")
            return
        # If a build ever ships with a stale APP_VERSION, don't nag about the version just installed
        self.skipped_version = info["version"]
        minimized = self.minimized_to_tray
        self.quit_application()   # saves settings and tasks before the new copy reads them
        try:
            self._relaunch(minimized)
        except Exception as e:
            print(f"Update installed, but restart failed: {e}")

    def _replace_files(self, found):
        mapping = self._update_file_map()
        written, moved = [], []   # moved: (target, backup)
        try:
            # Write every new file first, so a full disk or missing permission changes nothing
            for src, name in mapping.items():
                new = self.script_dir / (name + ".new")
                new.write_bytes(found[src])
                if not IS_WINDOWS:
                    os.chmod(new, 0o755)
                written.append(new)
            for src, name in mapping.items():
                target = self.script_dir / name
                backup = self.script_dir / (name + ".old")
                if target.exists():
                    if backup.exists():
                        backup.unlink()
                    os.replace(target, backup)   # Windows allows renaming the running .exe
                    moved.append((target, backup))
                os.replace(self.script_dir / (name + ".new"), target)
        except Exception:
            for target, backup in reversed(moved):
                try:
                    os.replace(backup, target)
                except OSError:
                    pass
            for new in written:
                try:
                    new.unlink()
                except OSError:
                    pass
            raise

    def _relaunch(self, minimized):
        exe = str(self.script_dir / os.path.basename(sys.executable))
        args = [exe] + (["--minimized"] if minimized else [])
        # Start a fresh PyInstaller instance instead of reusing this one's unpacked files
        env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
        kw = dict(cwd=str(self.script_dir), env=env, close_fds=True,
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if IS_WINDOWS:
            kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        subprocess.Popen(args, **kw)

    def _install_failed(self, msg):
        self.updating = False
        self._set_update_buttons(True)
        if self.latest_release:
            self.show_update_banner(self.latest_release)   # restores the normal bar text
        if messagebox.askyesno("Update failed", f"The update could not be installed:\n{msg}\n\n"
                                                "Your current version was left as it was. "
                                                "Open the download page instead?"):
            self.open_release_page()

    def _cleanup_old_update(self):
        for name in self._update_file_map().values():
            for suffix in (".old", ".new"):
                try:
                    (self.script_dir / (name + suffix)).unlink()
                except OSError:
                    pass   # still locked; tried again on next start



def main():
    root = tk.Tk()
    YouTubeDownloaderGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
