[app]
title = Tak Playlist Downloader
package.name = takdownloader
package.domain = io.github.we34ty
source.dir = .
source.include_exts = py,png,json
version = 1.1.0

# yt-dlp is pure Python. ffpyplayer_codecs makes the ffmpeg recipe build every encoder/muxer
# plus libshine (MP3), libx264 and libvpx. openssl gives ffmpeg and Python HTTPS.
requirements = python3,kivy,pyjnius,android,openssl,certifi,ffmpeg,ffpyplayer_codecs,yt-dlp,yt-dlp-ejs,mutagen

orientation = portrait
fullscreen = 0

# Foreground service for long downloads (type is added to the manifest by p4a_hook.py)
services = Worker:service.py:foreground

android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK, FOREGROUND_SERVICE, FOREGROUND_SERVICE_DATA_SYNC, POST_NOTIFICATIONS, MANAGE_EXTERNAL_STORAGE, READ_EXTERNAL_STORAGE, WRITE_EXTERNAL_STORAGE

android.api = 35
android.minapi = 24
android.build_tools_version = 35.0.0
android.archs = arm64-v8a
android.accept_sdk_license = True

# QuickJS-NG (JavaScript runtime for yt-dlp). Shipped as a "native library" because Android
# only lets apps run executables from the APK's native library folder. CI downloads it.
android.add_libs_arm64_v8a = bin/arm64-v8a/libqjs.so

# "Share -> Tak Playlist Downloader" from the YouTube app or a browser
android.manifest.intent_filters = intent_filters.xml

# The ffmpeg executable recipe change (kivy/python-for-android#3276) is on develop
p4a.branch = develop
p4a.hook = p4a_hook.py

[buildozer]
log_level = 2
warn_on_root = 1
