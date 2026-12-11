"""DragShift.exe: the windowless program autostart, --background and the workers run as.

The builds go to a temporary folder, except the one test that runs the exe, which needs the
venv's ``pyvenv.cfg`` one folder up and so builds the real ``<venv>\\DragShift``.
"""

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
import win32api

from dragshift import __version__
from dragshift.platform import app_exe

GUI, CONSOLE = 2, 3


def subsystem(exe: Path) -> int:
    data = exe.read_bytes()
    (pe,) = struct.unpack_from("<I", data, 0x3C)
    return struct.unpack_from("<H", data, pe + 24 + 68)[0]


def string(exe: Path, key: str) -> str:
    return win32api.GetFileVersionInfo(str(exe), rf"\StringFileInfo\040904B0\{key}")


@pytest.fixture
def built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(app_exe, "folder", lambda: tmp_path / "DragShift")
    return app_exe.ensure()


def test_it_is_a_windowless_program_named_dragshift(built: Path) -> None:
    assert built.name == "DragShift.exe"
    assert subsystem(built) == GUI  # never opens a console
    assert string(built, "FileDescription") == "DragShift"  # what Task Manager shows
    assert string(built, "ProductName") == "DragShift"
    assert string(built, "FileVersion") == __version__
    assert (built.parent / f"python{sys.version_info[0]}{sys.version_info[1]}.dll").exists()


def test_it_carries_the_dragshift_icon_and_no_python_icon(built: Path) -> None:
    images = app_exe._ico_images(app_exe.ICO.read_bytes())
    assert app_exe._names(built, app_exe.RT_ICON) == list(range(1, len(images) + 1))
    assert app_exe._names(built, app_exe.RT_GROUP_ICON) == [1]


def test_it_is_built_once_and_rebuilt_for_a_new_version(
    built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = built.stat().st_mtime_ns
    assert app_exe.ensure().stat().st_mtime_ns == first  # up to date: left alone
    monkeypatch.setattr(app_exe, "__version__", "9.8.7")
    assert string(app_exe.ensure(), "FileVersion") == "9.8.7"


def test_without_it_dragshift_still_starts_with_pythonw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_exe, "folder", lambda: tmp_path / "missing" / "DragShift")
    assert app_exe.windowless() == app_exe.pythonw()  # no parent folder: the build fails


def test_an_exe_in_use_is_kept_when_it_cannot_be_rebuilt(
    built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked() -> Path:
        raise PermissionError("in use")

    monkeypatch.setattr(app_exe, "ensure", locked)
    assert app_exe.windowless() == built


def test_fix_spawn_leaves_a_normal_interpreter_alone() -> None:
    before = sys._base_executable  # type: ignore[attr-defined]
    app_exe.fix_spawn()
    assert sys._base_executable == before  # type: ignore[attr-defined]


def test_it_runs_dragshift_and_its_workers_run_as_it_too(tmp_path: Path) -> None:
    exe = app_exe.ensure()
    out = tmp_path / "out.json"
    script = tmp_path / "probe.py"
    script.write_text(
        "import json, sys\n"
        "from concurrent.futures import ProcessPoolExecutor\n"
        "import multiprocessing\n"
        "from dragshift.platform import app_exe\n"
        "if __name__ == '__main__':\n"
        "    app_exe.fix_spawn()\n"
        "    ctx = multiprocessing.get_context('spawn')\n"
        "    with ProcessPoolExecutor(1, mp_context=ctx) as pool:\n"
        "        worker = pool.submit(eval, '__import__(\"sys\").executable').result()\n"
        "    json.dump({'main': sys.executable, 'worker': str(worker)}, open(sys.argv[1], 'w'))\n",
        encoding="utf-8",
    )
    subprocess.run([str(exe), str(script), str(out)], check=True, timeout=120)
    seen = json.loads(out.read_text(encoding="utf-8"))
    assert Path(seen["main"]) == exe
    assert Path(seen["worker"]) == exe  # shows as DragShift in Task Manager too
