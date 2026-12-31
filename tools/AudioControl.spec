# SPDX-License-Identifier: GPL-3.0-only
# PyInstaller 6.16.0, Windows x64, CPython 3.11.
from pathlib import Path
src = Path(SPECPATH).parent / "clients"
ico = str(src / "ac.ico")
def build(script, files, console, exe, folder):
    skip = ["numpy", "PIL", "pytest", "setuptools", "pip", "matplotlib"]
    skip += ["viewer", "tkinter", "_tkinter"] if console else ["audioctl"]
    a = Analysis([str(src / script)], pathex=[str(src)], datas=[(str(src / n), ".") for n in files],
                 binaries=[], hiddenimports=[], excludes=skip, hookspath=[], hooksconfig={},
                 runtime_hooks=[], noarchive=False)
    app = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=exe,
              debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
              console=console, icon=ico, disable_windowed_traceback=False)
    return COLLECT(app, a.binaries, a.datas, strip=False, upx=False, name=folder)

cli = build("audioctl.py", ["mcp-tools.json"], True, "AudioControlAPI", "AudioControl")
