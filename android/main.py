"""
main.py - Tak Playlist Downloader for Android (Kivy).

Phone version of the desktop window: playlist URL, output folder, format, quality, delay,
archive recovery, cookies file, Start Download / Retry Failed / Stop, progress and log.
Downloads run in a foreground service (service.py) so they continue with the screen off.
Also accepts playlist links shared from the YouTube app (Share -> Tak).

Runs on a desktop too (python main.py) for testing; then jobs run in a thread.
"""

import json
import os
import re
import threading
import urllib.request
import webbrowser

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.label import Label
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.utils import platform

APP_VERSION = "1.1.0"   # stamped from the git tag by CI
GITHUB_REPO = "we34ty/Tak-Playlist-Downloader"
SERVICE_CLASS = "io.github.we34ty.takdownloader.ServiceWorker"   # package.domain + package.name + .Service<Name>
FORMATS = ["mp3", "m4a", "aac", "opus", "flac", "wav", "mp4", "webm", "mkv", "avi", "mov"]
QUALITIES = ["low", "mid", "high"]
COLORS = {"info": "8ab4f8", "ok": "81c995", "warn": "fdd663", "err": "f28b82"}
ANDROID = platform == "android"
URL_RE = re.compile(r"https?://\S+")

if ANDROID:
    from android import activity, mActivity
    from android.permissions import Permission, request_permissions
    from jnius import autoclass, cast
    BuildVersion = autoclass("android.os.Build$VERSION")
    Environment = autoclass("android.os.Environment")
    Intent = autoclass("android.content.Intent")
    Settings = autoclass("android.provider.Settings")
    Uri = autoclass("android.net.Uri")


def files_dir():
    if ANDROID:
        return mActivity.getFilesDir().getAbsolutePath()
    d = os.path.join(os.path.expanduser("~"), ".tak-android-test")
    os.makedirs(d, exist_ok=True)
    return d


def default_music_dir():
    if ANDROID:
        return os.path.join(Environment.getExternalStorageDirectory().getAbsolutePath(), "Music", "Tak")
    return os.path.join(os.path.expanduser("~"), "Music", "Tak")


def default_cookies():
    if ANDROID:
        p = os.path.join(Environment.getExternalStorageDirectory().getAbsolutePath(), "Download", "cookies.txt")
        return p if os.path.isfile(p) else ""
    return ""


def row(*widgets, height=48):
    box = BoxLayout(size_hint_y=None, height=dp(height), spacing=dp(6))
    for w in widgets:
        box.add_widget(w)
    return box


def lbl(text, width=None):
    l = Label(text=text, halign="left", valign="middle")
    if width:
        l.size_hint_x, l.width = None, dp(width)
    l.bind(size=lambda w, s: setattr(w, "text_size", s))
    return l


class TakApp(App):
    title = "Tak Playlist Downloader"

    def build(self):
        Window.softinput_mode = "below_target"
        self.files = files_dir()
        self.settings_path = os.path.join(self.files, "settings.json")
        self.log_path = os.path.join(self.files, "log.txt")
        self.status_path = os.path.join(self.files, "status.json")
        self.log_offset, self.log_lines = 0, []
        self.local_stop = threading.Event()
        s = self.load_settings()

        root = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        self.url = TextInput(text=s.get("url", ""), hint_text="Playlist URL", multiline=False)
        paste = Button(text="Paste", size_hint_x=None, width=dp(80), on_release=self.paste_url)
        root.add_widget(row(self.url, paste))
        self.out = TextInput(text=s.get("output_dir") or default_music_dir(), hint_text="Output folder", multiline=False)
        root.add_widget(row(lbl("Folder", 70), self.out))
        self.fmt = Spinner(text=s.get("format", "mp3"), values=FORMATS)
        self.quality = Spinner(text=s.get("quality", "mid"), values=QUALITIES)
        self.delay = TextInput(text=str(s.get("delay", 11)), multiline=False, input_filter="int",
                               size_hint_x=None, width=dp(60))
        root.add_widget(row(self.fmt, self.quality, lbl("Delay", 50), self.delay))
        self.archive = CheckBox(active=s.get("enable_archive", False), size_hint_x=None, width=dp(40))
        root.add_widget(row(self.archive, lbl("Recover deleted videos from archives")))
        self.cookies = TextInput(text=s.get("cookies_file") or default_cookies(),
                                 hint_text="cookies.txt path (optional)", multiline=False)
        root.add_widget(row(lbl("Cookies", 70), self.cookies))

        self.start_btn = Button(text="Start Download", on_release=lambda *_: self.start("download"))
        self.retry_btn = Button(text="Retry Failed", on_release=lambda *_: self.start("retry"))
        self.stop_btn = Button(text="Stop", disabled=True, on_release=self.stop)
        root.add_widget(row(self.start_btn, self.retry_btn, self.stop_btn, height=52))

        self.progress = ProgressBar(max=1, value=0, size_hint_y=None, height=dp(14))
        self.status = lbl("Ready")
        self.status.size_hint_y, self.status.height = None, dp(24)
        root.add_widget(self.progress)
        root.add_widget(self.status)

        self.log_label = Label(markup=True, size_hint_y=None, halign="left", valign="top", font_size="13sp")
        self.log_label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                            texture_size=lambda w, v: setattr(w, "height", v[1]))
        self.scroll = ScrollView()
        self.scroll.add_widget(self.log_label)
        root.add_widget(self.scroll)

        self.update_btn = Button(text="", size_hint_y=None, height=0, opacity=0, on_release=self.open_release)
        root.add_widget(self.update_btn)

        Clock.schedule_interval(self.poll, 0.5)
        return root

    def on_start(self):
        if ANDROID:
            self.ask_permissions()
            activity.bind(on_new_intent=self.handle_intent)
            self.handle_intent(mActivity.getIntent())
        self.load_log(reset=True)
        threading.Thread(target=self.check_update, daemon=True).start()

    # ---------- settings ----------
    def load_settings(self):
        try:
            with open(self.settings_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def current_settings(self):
        return {"url": self.url.text.strip(), "output_dir": self.out.text.strip(), "format": self.fmt.text,
                "quality": self.quality.text, "delay": int(self.delay.text or 11),
                "enable_archive": self.archive.active, "cookies_file": self.cookies.text.strip()}

    def save_settings(self):
        with open(self.settings_path, "w", encoding="utf-8") as f:
            json.dump(self.current_settings(), f, indent=2)

    def on_pause(self):
        self.save_settings()
        return True

    # ---------- Android ----------
    def ask_permissions(self):
        perms = []
        if BuildVersion.SDK_INT >= 33:
            perms.append("android.permission.POST_NOTIFICATIONS")
        if BuildVersion.SDK_INT < 30:
            perms += [Permission.READ_EXTERNAL_STORAGE, Permission.WRITE_EXTERNAL_STORAGE]
        if perms:
            request_permissions(perms)
        if BuildVersion.SDK_INT >= 30 and not Environment.isExternalStorageManager():
            # Needed to save into Music/ and read cookies.txt from Download/
            self.add_log("Allow 'All files access' so Tak can save into your Music folder.", "warn")
            intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                            Uri.parse("package:" + mActivity.getPackageName()))
            mActivity.startActivity(intent)

    def handle_intent(self, intent):
        """Playlist shared from YouTube or a browser."""
        try:
            if intent and intent.getAction() == Intent.ACTION_SEND:
                text = intent.getStringExtra(Intent.EXTRA_TEXT) or ""
                m = URL_RE.search(text)
                if m:
                    Clock.schedule_once(lambda dt: setattr(self.url, "text", m.group(0)))
        except Exception:
            pass

    def paste_url(self, *_):
        from kivy.core.clipboard import Clipboard
        m = URL_RE.search(Clipboard.paste() or "")
        if m:
            self.url.text = m.group(0)

    # ---------- jobs ----------
    def running(self):
        try:
            with open(self.status_path, encoding="utf-8") as f:
                return json.load(f).get("running", False)
        except Exception:
            return False

    def start(self, kind):
        if self.running():
            return
        job = self.current_settings()
        job["playlist_url"], job["kind"] = job.pop("url"), kind
        if kind == "download" and not job["playlist_url"]:
            self.status.text = "Paste a playlist URL first"
            return
        self.save_settings()
        with open(os.path.join(self.files, "job.json"), "w", encoding="utf-8") as f:
            json.dump(job, f)
        for p in (self.log_path, os.path.join(self.files, "stop.flag")):
            if os.path.exists(p):
                os.remove(p)
        with open(self.status_path, "w", encoding="utf-8") as f:
            json.dump({"running": True, "done": 0, "total": 0, "kind": kind}, f)
        self.load_log(reset=True)
        if ANDROID:
            autoclass(SERVICE_CLASS).start(mActivity, "")
        else:
            self.local_stop.clear()
            threading.Thread(target=self.run_local, args=(job,), daemon=True).start()

    def run_local(self, job):
        from tak_core import Engine

        def log(text, level="info"):
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": text, "l": level}) + "\n")

        def progress(done, total):
            with open(self.status_path, "w", encoding="utf-8") as f:
                json.dump({"running": True, "done": done, "total": total}, f)

        try:
            e = Engine(log, self.local_stop, progress)
            e.run_retry(job) if job["kind"] == "retry" else e.run_download(job)
        except Exception as ex:
            log(f"ERROR: {ex}", "err")
        with open(self.status_path, "w", encoding="utf-8") as f:
            json.dump({"running": False}, f)

    def stop(self, *_):
        open(os.path.join(self.files, "stop.flag"), "w").close()
        self.local_stop.set()
        self.status.text = "Stopping..."

    # ---------- log / status ----------
    def add_log(self, text, level="info"):
        safe = text.replace("&", "&amp;").replace("[", "&bl;").replace("]", "&br;")
        self.log_lines.append(f"[color={COLORS.get(level, 'ffffff')}]{safe}[/color]")
        self.log_lines = self.log_lines[-400:]
        self.log_label.text = "\n".join(self.log_lines)
        Clock.schedule_once(lambda dt: setattr(self.scroll, "scroll_y", 0))

    def load_log(self, reset=False):
        if reset:
            self.log_offset, self.log_lines = 0, []
            self.log_label.text = ""
        if not os.path.exists(self.log_path):
            return
        with open(self.log_path, encoding="utf-8") as f:
            f.seek(self.log_offset)
            chunk = f.read()
            self.log_offset = f.tell()
        for line in chunk.splitlines():
            try:
                d = json.loads(line)
                self.add_log(d["t"], d.get("l", "info"))
            except Exception:
                pass

    def poll(self, dt):
        self.load_log()
        try:
            with open(self.status_path, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {}
        busy = st.get("running", False)
        self.start_btn.disabled = self.retry_btn.disabled = busy
        self.stop_btn.disabled = not busy
        total = st.get("total") or 0
        self.progress.max, self.progress.value = max(total, 1), st.get("done", 0)
        if busy:
            self.status.text = f"Working: {st.get('done', 0)} / {total}" if total else "Working..."
        elif self.status.text.startswith(("Working", "Stopping")):
            self.status.text = "Done"

    # ---------- updates ----------
    def check_update(self):
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                                         headers={"User-Agent": f"TakPlaylistDownloader/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                tag = json.loads(r.read().decode()).get("tag_name", "")
        except Exception:
            return

        def ver(t):
            n = [int(x) for x in re.findall(r"\d+", t.split("-")[0])[:3]]
            return tuple(n + [0] * (3 - len(n)))

        if ver(tag) > ver(APP_VERSION):
            def show(dt):
                self.update_btn.text = f"Update available: {tag} (tap to download)"
                self.update_btn.height, self.update_btn.opacity = dp(44), 1
            Clock.schedule_once(show)

    def open_release(self, *_):
        webbrowser.open(f"https://github.com/{GITHUB_REPO}/releases/latest")


if __name__ == "__main__":
    TakApp().run()
