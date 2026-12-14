# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from importlib.util import find_spec

# Importing pystray on Linux connects to an X display, which CI runners don't have.
# Never import it here, and force its dummy backend for any PyInstaller hook subprocesses.
os.environ['PYSTRAY_BACKEND'] = 'dummy'

datas = []
binaries = []
hiddenimports = []

if find_spec('pystray') is not None:
    hiddenimports += ['pystray', 'pystray._base', 'pystray._util', 'PIL.Image', 'PIL.ImageDraw']
    if sys.platform == 'win32':
        hiddenimports += ['pystray._win32', 'pystray._util.win32']
    elif sys.platform == 'darwin':
        hiddenimports += ['pystray._darwin']
    else:
        hiddenimports += ['pystray._xorg', 'pystray._appindicator', 'pystray._gtk',
                          'pystray._util.gtk', 'pystray._util.notify_dbus',
                          'Xlib', 'Xlib.display', 'Xlib.XK', 'Xlib.threaded']
else:
    print('pystray not installed - building without system tray support')

a = Analysis(
    ['Tak-Playlist-Downloader.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Tak-Playlist-Downloader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
