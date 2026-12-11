"""``DragShift.exe``: the windowless program DragShift runs as (FR-6.2, FR-7.2).

Autostart, ``--background`` and the worker processes start ``<venv>\\DragShift\\DragShift.exe``
instead of the venv's ``Scripts\\pythonw.exe``, for two reasons:

- uv can make a venv whose ``Scripts\\pythonw.exe`` is a copy of the console launcher, so the
  "windowless" start opened a console that printed every log line.
- Task Manager names a process by the description in its version resource: it said "Python".

The exe is the base interpreter's own ``pythonw.exe`` (GUI subsystem: never a console), copied
with the DLLs next to it into ``<venv>\\DragShift\\``, with DragShift's name in its version
resource and DragShift's icon (``dragshift.ico``: ``ui.tray.draw_icon`` in the Glacier accent).
Python finds the venv from ``pyvenv.cfg`` one folder up, so the installed packages load as
usual. It is rebuilt when the base interpreter or DragShift's version changes.
"""

import ctypes
import logging
import os
import shutil
import struct
import sys
from ctypes import wintypes
from pathlib import Path

from dragshift import __version__

log = logging.getLogger(__name__)

NAME = "DragShift"
EXE = f"{NAME}.exe"
ICO = Path(__file__).with_name("dragshift.ico")
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG = 1033  # en-US: the language of python.org's own resources
LOAD_LIBRARY_AS_DATAFILE = 0x2

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
_k32.BeginUpdateResourceW.restype = wintypes.HANDLE
_k32.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                 wintypes.WORD, ctypes.c_void_p, wintypes.DWORD]  # fmt: skip
_k32.UpdateResourceW.restype = wintypes.BOOL
_k32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
_k32.EndUpdateResourceW.restype = wintypes.BOOL
_k32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
_k32.LoadLibraryExW.restype = wintypes.HMODULE
_k32.FreeLibrary.argtypes = [wintypes.HMODULE]
_ENUM_NAMES = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)
_k32.EnumResourceNamesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, _ENUM_NAMES,
                                    ctypes.c_void_p]  # fmt: skip


def folder() -> Path:
    return Path(sys.prefix, NAME)


def path() -> Path:
    return folder() / EXE


def pythonw() -> Path:
    """The venv's windowless launcher: the fallback when ``DragShift.exe`` can't be built."""
    exe = Path(sys.executable)
    return exe if exe.name.lower() == "pythonw.exe" else exe.with_name("pythonw.exe")


def windowless() -> Path:
    """The program to start DragShift with, without a console."""
    try:
        return ensure()
    except OSError as e:
        if path().exists():  # e.g. its DLLs are in use by the DragShift running now
            return path()
        log.warning("could not build %s, starting with pythonw instead: %s", EXE, e)
        return pythonw()


def fix_spawn() -> None:
    """Let workers start as ``DragShift.exe`` too. In a venv, multiprocessing starts
    ``sys._base_executable``: here a ``DragShift.exe`` in the base interpreter's folder, which
    does not exist."""
    if Path(sys.executable).name.lower() == EXE.lower():
        sys._base_executable = sys.executable  # type: ignore[attr-defined]


def ensure() -> Path:
    """Build ``DragShift.exe`` if it is missing or stale, and return it. Raises ``OSError``."""
    src = Path(sys.base_prefix, "pythonw.exe")
    st = src.stat()
    stamp = f"{src}|{st.st_size}|{st.st_mtime_ns}|{__version__}"
    stamp_file = folder() / "build.txt"
    exe = path()
    if exe.exists() and stamp_file.exists() and stamp_file.read_text("utf-8") == stamp:
        return exe
    folder().mkdir(exist_ok=True)
    for dll in Path(sys.base_prefix).glob("*.dll"):  # python3XX.dll, python3.dll, vcruntime
        shutil.copy2(dll, folder() / dll.name)
    tmp = exe.with_suffix(".tmp")
    shutil.copy2(src, tmp)
    brand(tmp, src)
    os.replace(tmp, exe)
    stamp_file.write_text(stamp, "utf-8")
    log.info("built %s from %s", exe, src)
    return exe


# --- resources -------------------------------------------------------------------------------
def brand(exe: Path, src: Path) -> None:
    """Give ``exe`` (a copy of ``src``) DragShift's icon and version resource."""
    old_icons = {kind: _names(src, kind) for kind in (RT_ICON, RT_GROUP_ICON)}
    h = _k32.BeginUpdateResourceW(str(exe), False)
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    ok = False
    try:
        for kind, names in old_icons.items():
            for name in names:  # Python's icons go; ours take their place
                _k32.UpdateResourceW(h, kind, name, LANG, None, 0)
        group = struct.pack("<HHH", 0, 1, 0)
        icons = _ico_images(ICO.read_bytes())
        for nid, (entry, data) in enumerate(icons, 1):
            _update(h, RT_ICON, nid, data)
            group += entry[:12] + struct.pack("<H", nid)  # GRPICONDIRENTRY: id for the offset
        group = group[:4] + struct.pack("<H", len(icons)) + group[6:]
        _update(h, RT_GROUP_ICON, 1, group)
        _update(h, RT_VERSION, 1, version_info(__version__))
        ok = True
    finally:
        if not _k32.EndUpdateResourceW(h, not ok) and ok:
            raise ctypes.WinError(ctypes.get_last_error())


def _update(h: int, kind: int, name: int, data: bytes) -> None:
    buf = ctypes.create_string_buffer(data, len(data))
    if not _k32.UpdateResourceW(h, kind, name, LANG, buf, len(data)):
        raise ctypes.WinError(ctypes.get_last_error())


def _names(exe: Path, kind: int) -> list[int | str]:
    module = _k32.LoadLibraryExW(str(exe), None, LOAD_LIBRARY_AS_DATAFILE)
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    names: list[int | str] = []

    def found(_m: int, _t: int, name: int, _p: int) -> bool:
        names.append(name if name < 0x10000 else ctypes.wstring_at(name))  # IS_INTRESOURCE
        return True

    try:
        _k32.EnumResourceNamesW(module, kind, _ENUM_NAMES(found), None)
    finally:
        _k32.FreeLibrary(module)
    return names


def _ico_images(ico: bytes) -> list[tuple[bytes, bytes]]:
    """(ICONDIRENTRY, image) for each image in an .ico file."""
    (count,) = struct.unpack_from("<H", ico, 4)
    images = []
    for i in range(count):
        entry = ico[6 + 16 * i : 22 + 16 * i]
        size, offset = struct.unpack_from("<II", entry, 8)
        images.append((entry, ico[offset : offset + size]))
    return images


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 4)


def _node(key: str, value: bytes = b"", *, text: bool = False, children: list[bytes] = []) -> bytes:  # noqa: B006
    """One VS_VERSIONINFO block: header, key, value, then the child blocks, each 4-aligned."""
    body = _pad(b"\0" * 6 + (key + "\0").encode("utf-16-le")) + value
    for child in children:
        body = _pad(body) + child
    value_len = len(value) // 2 if text else len(value)  # text: in WCHARs
    return struct.pack("<HHH", len(body), value_len, 1 if text else 0) + body[6:]


def version_info(version: str) -> bytes:
    """A VS_VERSIONINFO resource naming the program DragShift."""
    parts = [int(p) for p in version.split(".")[:4] if p.isdigit()] + [0] * 4
    ms, ls = parts[0] << 16 | parts[1], parts[2] << 16 | parts[3]
    fixed = struct.pack(
        "<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x00040004, 1, 0, 0, 0
    )  # signature, struct version, file and product version, flags, VOS_NT_WINDOWS32, VFT_APP
    strings = {
        "FileDescription": NAME,
        "ProductName": NAME,
        "FileVersion": version,
        "ProductVersion": version,
        "InternalName": NAME,
        "OriginalFilename": EXE,
        "Comments": "Python's pythonw.exe, renamed to run DragShift",
    }
    table = [_node(k, (v + "\0").encode("utf-16-le"), text=True) for k, v in strings.items()]
    return _node(
        "VS_VERSION_INFO",
        fixed,
        children=[
            _node("StringFileInfo", text=True, children=[_node("040904B0", text=True, children=table)]),
            _node("VarFileInfo", text=True, children=[_node("Translation", struct.pack("<HH", 0x0409, 1200))]),
        ],
    )  # fmt: skip
