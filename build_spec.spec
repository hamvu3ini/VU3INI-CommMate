# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec for VU3INI CommMate. Run by build.py, which first writes
# app\_version.py and build\version_info.txt.
#
# Bundles: Python runtime, PySide6 (Qt, LGPL), Playwright driver (node.exe),
# every library, the assets (logo, terms, help) and the portable Chromium.
# Output: <work>\dist\VU3INI-CommMate\VU3INI-CommMate.exe (one-folder build).

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
import playwright

ROOT = Path(SPECPATH)
APP = ROOT / "app"
pw_driver = Path(playwright.__file__).parent / "driver"
chromium = ROOT / "browser" / "chromium"
version_file = ROOT / "build" / "version_info.txt"

if not (chromium / "chrome.exe").is_file():
    raise SystemExit(f"[build_spec] Bundled Chromium missing: {chromium}\\chrome.exe")

datas = [
    (str(APP / "assets"), "assets"),
    (str(APP / "selectors.example.json"), "."),
    (str(pw_driver), "playwright/driver"),
    (str(chromium), "browser/chromium"),
]
hiddenimports = (collect_submodules("playwright") + collect_submodules("dns")
                 + ["_version", "selftest", "argon2", "argon2._password_hasher", "_cffi_backend",
                    "phonenumbers", "openpyxl", "qrcode", "PIL.Image"])

a = Analysis(
    [str(APP / "main.py")],
    pathex=[str(APP)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PyQt5", "PyQt6", "pytest",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtPdf", "PySide6.QtSql",
              "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtUiTools"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="VU3INI-CommMate",
          icon=str(APP / "assets" / "icon.ico"),
          version=str(version_file) if version_file.is_file() else None,
          console=False, debug=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False,
               name="VU3INI-CommMate")
