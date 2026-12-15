# Android

`Tak-Playlist-Downloader-Android.apk` is attached to each release. Install it (allow "install unknown apps" for your browser or file manager), open it and allow **All files access** and notifications when asked.

## Usage

1. Paste a playlist URL, or share a playlist from the YouTube app to **Tak Playlist Downloader**
2. Pick the output folder (default `Music/Tak`), format, quality and delay
3. Tap **Start Download**. Downloads keep running with the screen off, with progress shown in a notification
4. **Retry Failed** retries failed videos and looks up deleted ones in web archives

The folder uses the same `.TakData` files as the desktop version, so you can copy a music folder between PC and phone and carry on where you left off.

## Differences from desktop

| | Android |
| --- | --- |
| Cookies | Only from a cookies file. Export `cookies.txt` on a PC (see Cookies above), copy it to the phone's `Download` folder and it's picked up automatically |
| JavaScript runtime | QuickJS-NG is bundled instead of deno |
| MP3 encoder | libshine (constant bitrate) instead of LAME |
| Opus | Kept as the original Opus stream from YouTube, not re-encoded |
| Scheduler, Archive Check, system tray | Not available yet |
| Video conversion (avi, mov, or webm from mp4) | Works, but re-encoding on a phone is slow |

If Android pauses downloads in the background, turn off battery optimisation for the app (Settings > Apps > Tak Playlist Downloader > Battery > Unrestricted).

## Building

GitHub Actions builds the APK whenever a `v*` tag is pushed. To build it yourself on Linux or WSL:

```
cd android
mkdir -p bin/arm64-v8a
curl -fsSL -o bin/arm64-v8a/libqjs.so https://github.com/quickjs-ng/quickjs/releases/latest/download/qjs-linux-aarch64
pip install buildozer cython
buildozer android debug
```

### Signing key (needed for updates)

Android only installs an update over an existing app when both are signed with the same key. Without a key the CI builds a debug APK with a fresh key each time, so every update means uninstalling first. Create a key once:

```
keytool -genkey -v -keystore tak.keystore -alias tak -keyalg RSA -keysize 2048 -validity 10000
base64 -w0 tak.keystore
```

Add these repository secrets (Settings > Secrets and variables > Actions): `ANDROID_KEYSTORE_B64` (the base64 output), `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` (`tak`) and `ANDROID_KEY_PASSWORD`. Keep `tak.keystore` safe and out of git.

To test the screen on a PC: `pip install kivy yt-dlp`, then `python android/main.py` (needs ffmpeg on PATH).
