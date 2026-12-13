# Tak Playlist Downloader

Downloads YouTube playlists as audio or video with yt-dlp. Already downloaded videos are skipped, so you can stop and resume at any time. Deleted videos can be recovered from web archives.

## Running

**Windows:** extract the release into one folder and run `Tak-Playlist-Downloader.exe`.

**Linux:** extract the release, then:

```
chmod +x Tak-Playlist-Downloader *.sh
./Tak-Playlist-Downloader
```

**From source:** `python3 Tak-Playlist-Downloader.py`

These files must be in the same folder as the program:

| Windows | Linux |
| --- | --- |
| `Download-Playlist.ps1` | `Download-Playlist.sh` |
| `Retry-Failed.ps1` | `Retry-Failed.sh` |
| `Check-Archive.ps1` | `Check-Archive.sh` |
| `Tak-Common.ps1` | `Tak-Common.sh` |

## Dependencies

Downloaded automatically on first run:

- **Windows:** yt-dlp, ffmpeg/ffprobe and deno, saved next to the program
- **Linux:** yt-dlp and deno are downloaded. ffmpeg, curl, jq and python3 are installed with the package manager. If the GUI can't ask for a sudo password, install them yourself: `sudo apt install ffmpeg curl jq python3`

Optional: `pip install pystray pillow` for the system tray (when running from source). Linux also needs `python-xlib` or AppIndicator.

## Usage

1. Paste a playlist URL and choose an output folder
2. Click **Start Download**
3. Use **Retry Failed** later for videos that failed. Deleted videos are looked up in web archives, converted and moved into the folder
4. **Archive Check** lists which failed videos are archived and can export the list to a text file
5. **Scheduler** runs downloads automatically at set intervals or times

## Settings

| Setting | Description | Default |
| --- | --- | --- |
| Delay | Seconds between downloads | 11 |
| Format | mp3, m4a, aac, opus, flac, wav, mp4, webm, mkv, avi, mov | mp3 |
| Quality | low, mid, high | mid |
| Archive recovery | Search archives for deleted videos | off |
| Cookies from browser | Browser to take YouTube cookies from. `auto` tries installed browsers | auto |
| System tray | Keep running in the tray when the window is closed | on (Windows) |

On Windows, cookies from Chromium-based browsers often can't be read. Firefox works best.

## Folder Structure

```
Music/
├── .TakData/                        (hidden)
│   ├── download_config.json         saved settings for this folder
│   ├── downloaded_ids.txt
│   ├── failed_ids.txt               retried by Retry Failed
│   ├── permanently_failed_ids.txt   not on YouTube or in any archive
│   ├── recovered_ids.txt
│   └── staging/                     temporary downloads
├── Artist - Title.mp3
└── Artist - Title (1).mp3           different video with the same name
```

Delete `.TakData` to start over. To retry a permanently failed video, remove its ID from `permanently_failed_ids.txt`.

## Command Line

Settings are saved per folder, so `-p` is only needed the first time.

```
.\Download-Playlist.ps1 -p "URL" -o "D:\Music" -f mp3 -q mid -a
.\Retry-Failed.ps1 -o "D:\Music"
.\Check-Archive.ps1 -o "D:\Music" -s all -e default
```

On Linux use the `.sh` scripts with the same options.

**Download-Playlist / Retry-Failed**

| Option | Description | Default |
| --- | --- | --- |
| `-p URL` | Playlist URL (Download only) | saved |
| `-o DIR` | Output folder | current |
| `-t SEC` | Delay | 11 |
| `-f FORMAT` | Format | mp3 |
| `-q QUALITY` | low, mid, high | mid |
| `-b BROWSER` | auto, none, firefox, chrome, chromium, edge, brave, opera, vivaldi, dia (Windows), safari (macOS) | auto |
| `-a` | Archive recovery (Download only) | off |

**Check-Archive**

| Option | Description | Default |
| --- | --- | --- |
| `-o DIR` | Music folder | current |
| `-s SOURCE` | failed, permanent, all | failed |
| `-v IDS` | Comma separated video IDs | |
| `-e FILE` | Export results to a file (`default` = `.TakData/archive_check_results.txt`) | |
| `-t SEC` | Delay between lookups | 1 |

Ctrl+C stops a script. Run it again to continue.

## Building

- Windows: `.\build.ps1`
- Linux: `./build.sh`
- Linux build on Windows: `.\build-linux.ps1` (needs WSL: `wsl --install -d Ubuntu-22.04`)
- Both: push a `v*` tag and GitHub Actions builds Windows and Linux and attaches them to a release

Output goes to `dist/`. Ship the whole folder.

---

For personal use only. Downloading copyrighted content may violate YouTube's Terms of Service.
