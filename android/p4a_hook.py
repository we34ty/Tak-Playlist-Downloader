"""
p4a_hook.py - adds android:foregroundServiceType="dataSync" to the Worker service.
Android 14+ refuses to start a foreground service without a type.
Approach from kivy/kivy#9071 (Fector101). Safe to run more than once.
"""
from pathlib import Path

PACKAGE = "io.github.we34ty.takdownloader"
SERVICE = "Worker"
FG_TYPE = "dataSync"


def _patch(toolchain):
    manifest = Path(toolchain._dist.dist_dir) / "src" / "main" / "AndroidManifest.xml"
    if not manifest.exists():
        return
    text = manifest.read_text(encoding="utf-8")
    target = f'android:name="{PACKAGE}.Service{SERVICE.capitalize()}"'
    pos = text.find(target)
    if pos == -1:
        print(f"[p4a_hook] service {target} not found in manifest")
        return
    end = text.find("/>", pos)
    if "foregroundServiceType" in text[pos:end]:
        return
    text = text[:end] + f' android:foregroundServiceType="{FG_TYPE}"' + text[end:]
    manifest.write_text(text, encoding="utf-8")
    print(f"[p4a_hook] added foregroundServiceType={FG_TYPE}")


def before_apk_assemble(toolchain):
    _patch(toolchain)


def after_apk_build(toolchain):
    _patch(toolchain)
