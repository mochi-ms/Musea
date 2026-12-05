"""Automated single-file Windows EXE builder & Desktop deployer for Lyra."""

from __future__ import annotations

import ctypes
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
ICON_ICO = ASSETS / "lyra.ico"
DIST_EXE = ROOT / "dist" / "Lyra.exe"
DESKTOP_DIR = Path.home() / "Desktop"
DESKTOP_EXE = DESKTOP_DIR / "Lyra.exe"

VERSION_FILE = ROOT / "build_version_info.txt"

VERSION_TXT = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(2, 1, 0, 0),
    prodvers=(2, 1, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [
            StringStruct(u'CompanyName', u'Lyra Studio'),
            StringStruct(u'FileDescription', u'Lyra — Lyrics, Korean Pronunciation & Game Overlay'),
            StringStruct(u'FileVersion', u'2.1.0'),
            StringStruct(u'InternalName', u'Lyra'),
            StringStruct(u'OriginalFilename', u'Lyra.exe'),
            StringStruct(u'ProductName', u'Lyra Lyrics Studio'),
            StringStruct(u'ProductVersion', u'2.1.0')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
"""

EXCLUDES = [
    "tkinter", "_tkinter", "unittest", "test", "pdb", "doctest",
    "numpy", "scipy", "matplotlib", "pandas", "onnxruntime",
    "fitz", "pymupdf", "docx", "pptx", "openpyxl", "xlsxwriter", "lxml",
    "edge_tts", "genanki", "miniaudio", "PIL", "cv2", "torch",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.QtMultimediaWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtWebSockets",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtPrintSupport", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech", "PySide6.QtRemoteObjects",
]


def refresh_windows_shell_icons() -> None:
    """Notify Windows Explorer to refresh Desktop & file icons immediately."""
    try:
        SHCNE_ASSOCCHANGED = 0x08000000
        SHCNF_IDLIST = 0x0000
        ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
    except Exception:
        pass


def build() -> None:
    assert ICON_ICO.exists(), f"Missing icon: {ICON_ICO}"
    VERSION_FILE.write_text(VERSION_TXT, encoding="utf-8")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "Lyra",
        "--icon", str(ICON_ICO),
        "--version-file", str(VERSION_FILE),
        "--add-data", f"{ASSETS};assets",
        "--collect-all", "unidic_lite",
        "--collect-all", "fugashi",
        "--collect-all", "cmudict",
        "--collect-all", "pypinyin",
        "--collect-submodules", "yt_dlp",
        "--collect-data", "certifi",
        "--hidden-import", "PySide6.QtSvg",
        "--hidden-import", "PySide6.QtNetwork",
        "--hidden-import", "PySide6.QtMultimedia",
    ]
    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "main.py"))

    print("Running PyInstaller...")
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    assert DIST_EXE.exists(), "Build failed: dist/Lyra.exe not found!"
    size_mb = DIST_EXE.stat().st_size / (1024 * 1024)
    print(f"Built {DIST_EXE} ({size_mb:.1f} MB)")

    # Deploy cleanly to Windows Desktop (retry after stopping running Lyra if locked)
    DESKTOP_DIR.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Process -Name Lyra -ErrorAction SilentlyContinue | Stop-Process -Force"],
            check=False,
        )
        import time
        time.sleep(0.6)
    shutil.copy2(DIST_EXE, DESKTOP_EXE)
    refresh_windows_shell_icons()
    print(f"Deployed to Desktop: {DESKTOP_EXE}")


if __name__ == "__main__":
    build()
