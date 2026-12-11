"""Word documents → PDF through the user's own office suite (PRD §6.1 document row, DS-33).

Microsoft Word is used when it is installed (COM, the closest match to what the user sees in
Word), else LibreOffice (``soffice --headless``). With neither, the PDF petal is not shown
(FR-2.4).

- Word runs as its own hidden instance (``DispatchEx``), never the user's open Word, with alerts
  and macros off. A dummy password makes a password-protected document fail at once instead of
  waiting on a prompt nobody can see. The COM calls run on a helper thread so the job can poll
  for cancel; a cancel, or Word hanging past ``TIMEOUT_S``, kills that Word process.
- LibreOffice gets a throwaway profile per job, so it never hands the job to a LibreOffice the
  user has open and two jobs never share a profile. A fresh profile costs a few seconds.

Worker-only: win32com is imported inside the functions; the UI process imports this module to
check ``available()`` (winreg and a file check, both cheap).
"""

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
import winreg
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dragshift.engine.worker import JobContext

POLL_S = 0.1  # how often a running conversion is checked for cancel
TIMEOUT_S = 600  # a hidden Word or LibreOffice stuck this long is killed
GIVE_UP_S = 30  # after a cancel, how long to wait for Word to start so it can be killed
_NO_WINDOW = subprocess.CREATE_NO_WINDOW
# Word constants (Word VBA reference).
WD_ALERTS_NONE = 0
MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3  # no macros, whatever the user's Trust Center says
WD_EXPORT_FORMAT_PDF = 17
WD_EXPORT_CREATE_HEADING_BOOKMARKS = 1  # PDF bookmarks from the document's headings
WD_DO_NOT_SAVE_CHANGES = 0
# Never a real password: a protected document then fails with "The password is incorrect"
# instead of Word waiting on a password prompt in a window nobody can see.
_DUMMY_PASSWORD = "\x01"


class OfficeError(RuntimeError):
    """Word or LibreOffice could not convert the document."""


# --- what is installed ------------------------------------------------------------------------
@cache
def word_installed() -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID").Close()
    except OSError:
        return False
    return True


@cache
def soffice_exe() -> str | None:
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base and (exe := Path(base, "LibreOffice", "program", "soffice.exe")).is_file():
            return str(exe)
    return shutil.which("soffice")


def available() -> bool:
    return word_installed() or soffice_exe() is not None


# --- converting ------------------------------------------------------------------------------
def to_pdf(src: Path, dst: Path, ctx: "JobContext") -> bool:
    """Write ``src`` as a PDF to ``dst`` (the reserved ``.part``). Returns False if the job was
    cancelled; raises OfficeError if the conversion failed."""
    if word_installed():
        return _word(src, dst, ctx)
    if soffice_exe() is not None:
        return _libreoffice(src, dst, ctx)
    raise OfficeError("PDF needs Microsoft Word or LibreOffice")


def _kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)  # TerminateProcess on Windows
    except OSError:
        pass  # already gone


def _word(src: Path, dst: Path, ctx: "JobContext") -> bool:
    state: dict = {}  # pid, error: set by the COM thread

    def convert() -> None:
        import pythoncom
        import win32com.client
        import win32gui
        import win32process

        pythoncom.CoInitialize()
        word = doc = None
        try:
            word = win32com.client.DispatchEx("Word.Application")  # its own WINWORD.EXE
            # A unique title finds this instance's window, and through it the process to kill
            # on cancel. "OpusApp" is the class of Word's main window.
            caption = f"DragShift {uuid.uuid4()}"
            word.Caption = caption
            if hwnd := win32gui.FindWindow("OpusApp", caption):
                state["pid"] = win32process.GetWindowThreadProcessId(hwnd)[1]
            word.Visible = False
            word.DisplayAlerts = WD_ALERTS_NONE
            word.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
            doc = word.Documents.Open(
                str(src.absolute()),
                ConfirmConversions=False,
                ReadOnly=True,
                AddToRecentFiles=False,
                PasswordDocument=_DUMMY_PASSWORD,
                Visible=False,
                NoEncodingDialog=True,
            )
            ctx.progress(0.5, "Saving PDF")
            doc.ExportAsFixedFormat(
                str(dst.absolute()),
                WD_EXPORT_FORMAT_PDF,
                OpenAfterExport=False,
                CreateBookmarks=WD_EXPORT_CREATE_HEADING_BOOKMARKS,
            )
        except pythoncom.com_error as e:
            state["error"] = _word_message(e)
        except Exception as e:  # noqa: BLE001 - reported by the job thread
            state["error"] = str(e) or type(e).__name__
        finally:
            # Either fails when Word was killed (cancel) or never started; nothing left to close.
            with contextlib.suppress(Exception):
                if doc is not None:
                    doc.Close(WD_DO_NOT_SAVE_CHANGES)
            with contextlib.suppress(Exception):
                if word is not None:
                    word.Quit(WD_DO_NOT_SAVE_CHANGES)
            pythoncom.CoUninitialize()

    ctx.progress(0.0, "Opening in Word")
    thread = threading.Thread(target=convert, daemon=True)
    thread.start()
    deadline = time.monotonic() + TIMEOUT_S
    stop = None  # "cancel" or "timeout" once the job is to end early
    while thread.is_alive():
        thread.join(POLL_S)
        if stop is None:
            if ctx.cancelled():
                stop = "cancel"
            elif time.monotonic() > deadline:
                stop = "timeout"
            if stop is not None:
                deadline = time.monotonic() + GIVE_UP_S  # now: how long to wait for Word to go
        elif time.monotonic() > deadline:
            break  # Word never showed its window; leave the daemon thread behind
        if stop is not None and "pid" in state:  # Word may still be starting: kill it once up
            _kill(state.pop("pid"))  # the COM call in progress then fails at once
    if stop == "cancel":
        return False
    if stop == "timeout":
        raise OfficeError("Word stopped responding")
    if "error" in state:
        raise OfficeError(state["error"])
    return True


def _word_message(e: Exception) -> str:
    """A short message from a COM error: Word's own text, without the path it quotes."""
    info = getattr(e, "excepinfo", None)
    text = (info[2] if info and info[2] else None) or str(e)
    if "password" in text.lower():
        return "the document is password-protected"
    return f"Word could not convert it: {text.split(' (')[0].strip()}"


def _libreoffice(src: Path, dst: Path, ctx: "JobContext") -> bool:
    ctx.progress(0.0, "Converting with LibreOffice")
    # A killed soffice may hold its profile files for a moment: never fail the job on cleanup.
    with tempfile.TemporaryDirectory(prefix="dragshift-", ignore_cleanup_errors=True) as tmp:
        out = Path(tmp, "out")
        args = [
            soffice_exe(),
            f"-env:UserInstallation={Path(tmp, 'profile').as_uri()}",
            "--headless", "--norestore", "--nologo", "--nolockcheck", "--nodefault",
            "--convert-to", "pdf", "--outdir", str(out), str(src.absolute()),
        ]  # fmt: skip
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
        )
        deadline = time.monotonic() + TIMEOUT_S
        try:
            while True:
                try:
                    proc.wait(timeout=POLL_S)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if ctx.cancelled():
                    return False
                if time.monotonic() > deadline:
                    raise OfficeError("LibreOffice stopped responding")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        pdf = out / f"{src.stem}.pdf"
        if not pdf.is_file():  # soffice exits 0 or 1 alike; the file is what counts
            raise OfficeError("LibreOffice could not open the document")
        shutil.copyfile(pdf, dst)
    return True
