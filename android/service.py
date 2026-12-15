"""
service.py - foreground service that runs a download / retry job.

Android stops normal apps soon after they leave the screen, which would cut off long playlists.
This runs as a foreground "dataSync" service with a notification, so it keeps going while the
phone is locked. It talks to the app through files in the app's private folder:
  job.json     job settings written by the app
  log.txt      log lines (the app tails this file)
  status.json  running state and progress
  stop.flag    created by the app to request a stop
"""

import json
import os
import threading
import time
import traceback

from jnius import autoclass

PythonService = autoclass("org.kivy.android.PythonService")
PythonActivity = autoclass("org.kivy.android.PythonActivity")
BuildVersion = autoclass("android.os.Build$VERSION")
Context = autoclass("android.content.Context")
Intent = autoclass("android.content.Intent")
PendingIntent = autoclass("android.app.PendingIntent")
NotificationBuilder = autoclass("android.app.Notification$Builder")
NotificationChannel = autoclass("android.app.NotificationChannel")
NotificationManager = autoclass("android.app.NotificationManager")
ServiceInfo = autoclass("android.content.pm.ServiceInfo")
Drawable = autoclass("android.R$drawable")

service = PythonService.mService
FILES = service.getFilesDir().getAbsolutePath()
LOG = os.path.join(FILES, "log.txt")
STATUS = os.path.join(FILES, "status.json")
STOP = os.path.join(FILES, "stop.flag")
JOB = os.path.join(FILES, "job.json")
CHANNEL, NOTE_ID = "tak_downloads", 1

manager = service.getSystemService(Context.NOTIFICATION_SERVICE)
if BuildVersion.SDK_INT >= 26:
    manager.createNotificationChannel(
        NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW))


def build_note(title, text, done=0, total=0):
    b = NotificationBuilder(service, CHANNEL) if BuildVersion.SDK_INT >= 26 else NotificationBuilder(service)
    intent = Intent(service, PythonActivity)
    intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_NEW_TASK)
    b.setContentIntent(PendingIntent.getActivity(service, 0, intent, PendingIntent.FLAG_IMMUTABLE))
    b.setSmallIcon(Drawable.stat_sys_download)
    b.setContentTitle(title)
    b.setContentText(text)
    b.setOngoing(True)
    b.setOnlyAlertOnce(True)
    if total:
        b.setProgress(total, done, False)
    return b.build()


fg_type = ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC if BuildVersion.SDK_INT >= 29 else 0
if BuildVersion.SDK_INT >= 29:
    service.startForeground(NOTE_ID, build_note("Tak Playlist Downloader", "Starting..."), fg_type)
else:
    service.startForeground(NOTE_ID, build_note("Tak Playlist Downloader", "Starting..."))

# Keep the CPU awake while downloading with the screen off
wakelock = service.getSystemService(Context.POWER_SERVICE).newWakeLock(1, "Tak::Download")  # PARTIAL_WAKE_LOCK
wakelock.acquire()

log_lock = threading.Lock()


def log(text, level="info"):
    with log_lock, open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": text, "l": level}) + "\n")


state = {"running": True, "done": 0, "total": 0, "kind": ""}


def write_status():
    with open(STATUS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(STATUS + ".tmp", STATUS)


def progress(done, total):
    state.update(done=done, total=total)
    write_status()
    manager.notify(NOTE_ID, build_note("Tak Playlist Downloader", f"{done} / {total}", done, total))


stop_event = threading.Event()


def watch_stop():
    while not stop_event.is_set():
        if os.path.exists(STOP):
            stop_event.set()
        time.sleep(1)


def main():
    if os.path.exists(STOP):
        os.remove(STOP)
    with open(JOB, encoding="utf-8") as f:
        job = json.load(f)
    state["kind"] = job.get("kind", "download")
    write_status()
    threading.Thread(target=watch_stop, daemon=True).start()
    try:
        from tak_core import Engine
        engine = Engine(log, stop_event, progress)
        rc = engine.run_retry(job) if job.get("kind") == "retry" else engine.run_download(job)
        log(f"Finished (code {rc})", "ok" if rc == 0 else "err")
    except Exception:
        log("ERROR: " + traceback.format_exc(), "err")
    finally:
        state["running"] = False
        write_status()
        stop_event.set()
        if wakelock.isHeld():
            wakelock.release()
        service.stopForeground(True)
        service.stopSelf()


main()
