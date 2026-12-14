#!/bin/bash
# build.sh - builds the Linux Tak-Playlist-Downloader executable with PyInstaller
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1

echo "========================================"
echo "Tak Playlist Downloader - Build Script"
echo "========================================"

command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 not found"; exit 1; }
python3 -c "import tkinter" 2>/dev/null || { echo "ERROR: tkinter missing - install it (e.g. sudo apt install python3-tk)"; exit 1; }

# Use a virtual environment so this works on distros with an externally managed Python
if [ ! -d .build-venv ]; then
    python3 -m venv .build-venv || { echo "ERROR: could not create venv (try: sudo apt install python3-venv)"; exit 1; }
fi
. .build-venv/bin/activate
python -m pip install --upgrade pip pyinstaller >/dev/null || { echo "ERROR: failed to install PyInstaller"; exit 1; }
# Optional system tray support (pystray's X11 backend needs python-xlib)
python -m pip install --upgrade pystray pillow python-xlib >/dev/null || echo "WARN: pystray not installed - tray will be unavailable"

rm -rf build dist
# pystray must not try to open a display during the build (headless CI)
PYSTRAY_BACKEND=dummy python -m PyInstaller --noconfirm --clean Tak-Playlist-Downloader.spec || { echo "BUILD FAILED"; exit 1; }
deactivate

for script in Download-Playlist.sh Retry-Failed.sh Check-Archive.sh Tak-Common.sh; do
    if [ -f "$script" ]; then
        cp "$script" dist/ && chmod +x "dist/$script" && echo "  [OK] $script"
    else
        echo "  [MISSING] $script"
    fi
done
chmod +x dist/Tak-Playlist-Downloader 2>/dev/null

echo ""
echo "BUILD COMPLETE: dist/Tak-Playlist-Downloader"
echo "Ship everything in the 'dist' folder together."
