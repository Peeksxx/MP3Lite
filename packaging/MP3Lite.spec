import importlib.util
import os
import re

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(ROOT, "mp3player", "assets", "icon.ico")

with open(os.path.join(ROOT, "mp3player", "__init__.py"), encoding="utf-8") as fh:
    VERSION = re.search(r'__version__ = "([^"]+)"', fh.read()).group(1)
numbers = tuple(int(n) for n in VERSION.split(".")[:3]) + (0,)

datas = [
    (os.path.join(ROOT, "mp3player", "assets"), "assets"),
    (os.path.join(ROOT, "LICENSE"), "licenses"),
    (os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"), "licenses"),
    (os.path.join(ROOT, "docs", "licenses", "Python.txt"), "licenses"),
]
binaries = []
hiddenimports = ["mp3player.native", "miniaudio", "_miniaudio", "_cffi_backend", "audioop", "tinytag"]
for package in ("tinytag",):
    if importlib.util.find_spec(package) is not None:
        d, b, h = collect_all(package)
        datas += d
        binaries += b
        hiddenimports += h

excludes = [
    "numpy", "mutagen", "just_playback", "mpv", "vlc", "PIL", "pytest",
    "ssl", "_ssl", "_hashlib", "lzma", "_lzma", "bz2", "_bz2", "decimal", "_decimal",
    "_pydecimal", "xml", "xmlrpc", "pyexpat", "pydoc", "pydoc_data", "doctest", "unittest",
    "asyncio", "_asyncio", "_overlapped", "concurrent", "multiprocessing", "_multiprocessing",
    "lib2to3", "idlelib", "turtle", "turtledemo", "tkinter.tix", "curses", "_curses",
]

_UNUSED = ("tzdata", "msgs", "demos", "images")


def _wanted(entry):
    parts = entry[0].replace("\\", "/").split("/")
    return not (parts[0] in ("_tcl_data", "_tk_data", "tcl", "tk") and any(p in _UNUSED for p in parts[1:]))


version_file = os.path.join(ROOT, "build", "version_info.txt")
os.makedirs(os.path.dirname(version_file), exist_ok=True)
with open(version_file, "w", encoding="utf-8") as fh:
    fh.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Peeksxx'),
      StringStruct('FileDescription', 'MP3Lite audio player'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'MP3Lite'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 Peeksxx'),
      StringStruct('OriginalFilename', 'MP3Lite.exe'),
      StringStruct('ProductName', 'MP3Lite'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")

a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
a.datas = [entry for entry in a.datas if _wanted(entry)]
pyz = PYZ(a.pure)

common = dict(icon=ICON, version=version_file, console=False, upx=False, debug=False, strip=False)

portable = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="MP3Lite-portable", **common)

program = EXE(pyz, a.scripts, [], exclude_binaries=True, name="MP3Lite", **common)
folder = COLLECT(program, a.binaries, a.datas, name="MP3Lite", upx=False, strip=False)
