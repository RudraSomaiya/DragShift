"""Word documents → PDF through Word or LibreOffice (``converters/office.py``): output, password,
cancel, petals.

The conversions run on the office suite installed here and are skipped without one (CI has
neither). Samples are built with the bundled pandoc; nothing binary is committed.
"""

import faulthandler
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest

from dragshift.engine import registry
from dragshift.engine.converters import office
from dragshift.engine.converters.documents import pandoc_exe
from dragshift.engine.worker import JobContext, final_path, run_job

FUNC = "dragshift.engine.converters.documents:to_pdf"
TEXT = "Hello DragShift prints documents."
needs_word = pytest.mark.skipif(not office.word_installed(), reason="Microsoft Word not installed")
needs_soffice = pytest.mark.skipif(office.soffice_exe() is None, reason="LibreOffice not installed")


def make(path: Path) -> Path:
    md = path.with_suffix(".source.md")
    md.write_text(f"# Heading\n\n{TEXT}\n\n- one\n- two\n", encoding="utf-8")
    ext = path.suffix.lstrip(".")
    subprocess.run(
        [pandoc_exe(), "-f", "markdown", "-t", ext, "-s", "-o", str(path), str(md)],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    md.unlink()
    return path


def run(src: Path, ctx: JobContext | None = None) -> dict:
    before = src.read_bytes()
    result = run_job(FUNC, [[src]], {}, ctx or JobContext("t"))
    assert src.read_bytes() == before  # CONTRIBUTING.md rule 4
    result["outputs"] = [p.rename(final_path(p)) for p in result["outputs"]]
    return result


def pdf_text(path: Path) -> str:
    with pymupdf.open(path) as doc:
        return " ".join(page.get_text() for page in doc).replace("\n", " ")


def word_pids() -> set[int]:
    out = subprocess.run(
        ["tasklist", "/fi", "imagename eq WINWORD.EXE", "/fo", "csv", "/nh"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return {int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"WINWORD')}


@pytest.fixture
def libreoffice_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(office, "word_installed", lambda: False)


# --- Word ------------------------------------------------------------------------------------
@needs_word
@pytest.mark.parametrize("ext", ["docx", "odt", "rtf"])
def test_word_prints_the_document_to_pdf(tmp_path: Path, ext: str) -> None:
    result = run(make(tmp_path / f"Q3 notes.{ext}"))
    assert result["ok"], result["message"]
    (out,) = result["outputs"]
    assert out == tmp_path / "Q3 notes.pdf"
    assert out.read_bytes().startswith(b"%PDF")
    assert TEXT in pdf_text(out)


@needs_word
def test_word_never_prompts_for_a_password(tmp_path: Path) -> None:
    import pythoncom
    import win32com.client

    src = make(tmp_path / "plain.docx")
    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    try:
        doc = word.Documents.Open(str(src))
        doc.Password = "secret"
        doc.SaveAs2(str(tmp_path / "locked.docx"), 16)  # 16: wdFormatDocumentDefault
        doc.Close(0)
    finally:
        word.Quit(0)
    src.unlink()
    result = run(tmp_path / "locked.docx")
    assert result["message"] == "OfficeError: the document is password-protected"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["locked.docx"]


class CancelAfter:
    """A cancel flag that turns on ``delay`` seconds after it is made."""

    def __init__(self, delay: float) -> None:
        self.at = time.monotonic() + delay

    def __contains__(self, _job: object) -> bool:
        return time.monotonic() >= self.at


@pytest.fixture
def quiet_rpc_errors() -> Iterator[None]:
    """Killing Word makes the RPC runtime raise exceptions that COM catches and turns into a
    com_error; pytest's faulthandler would print each one as a "Windows fatal exception"."""
    faulthandler.disable()
    yield
    faulthandler.enable(sys.stderr)


@needs_word
@pytest.mark.parametrize("delay", [0.2, 3.0])  # while Word starts; once it is up
def test_cancel_kills_word_and_leaves_nothing(
    tmp_path: Path, delay: float, quiet_rpc_errors: None
) -> None:
    before = word_pids()
    src = make(tmp_path / "doc.docx")
    flags = CancelAfter(delay)
    result = run(src, JobContext("t", None, flags))
    if result["ok"]:  # this machine's Word finished first; nothing to cancel
        pytest.skip("Word converted before the cancel")
    assert result["message"] == "Cancelled"
    assert time.monotonic() - flags.at < 10
    assert sorted(p.name for p in tmp_path.iterdir()) == ["doc.docx"]
    deadline = time.monotonic() + 10
    while word_pids() - before and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not word_pids() - before  # no hidden Word left running


# --- LibreOffice -----------------------------------------------------------------------------
@needs_soffice
def test_libreoffice_prints_the_document_when_word_is_missing(
    tmp_path: Path, libreoffice_only: None
) -> None:
    result = run(make(tmp_path / "doc.docx"))
    assert result["ok"], result["message"]
    (out,) = result["outputs"]
    assert out == tmp_path / "doc.pdf"
    assert TEXT in pdf_text(out)


@needs_soffice
def test_libreoffice_reports_a_document_it_cannot_open(
    tmp_path: Path, libreoffice_only: None
) -> None:
    src = tmp_path / "broken.docx"
    src.write_bytes(b"PK\x03\x04 not really a zip")
    result = run(src)
    assert not result["ok"]
    assert result["message"].startswith("OfficeError: LibreOffice")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["broken.docx"]


def test_without_an_office_suite_the_job_says_what_is_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(office, "word_installed", lambda: False)
    monkeypatch.setattr(office, "soffice_exe", lambda: None)
    result = run(make(tmp_path / "doc.docx"))
    assert result["message"] == "OfficeError: PDF needs Microsoft Word or LibreOffice"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["doc.docx"]


# --- petals ----------------------------------------------------------------------------------
def labels(*names: str) -> list[str]:
    return [o.label for o in registry.ops_for([Path(n) for n in names], "convert")]


@pytest.mark.parametrize(("word", "soffice"), [(True, None), (False, "soffice.exe")])
def test_pdf_is_the_second_petal_with_either_suite(
    monkeypatch: pytest.MonkeyPatch, word: bool, soffice: str | None
) -> None:
    monkeypatch.setattr(office, "word_installed", lambda: word)
    monkeypatch.setattr(office, "soffice_exe", lambda: soffice)
    assert labels("a.docx") == ["PDF", "MD", "TXT", "HTML", "EPUB", "ODT", "RTF"]
    assert labels("a.odt", "b.rtf")[:2] == ["DOCX", "PDF"]
    for other in ("a.md", "a.txt", "a.html", "a.epub"):  # Markdown has its own PDF Op
        assert "convert.document.pdf" not in [
            o.id for o in registry.ops_for([Path(other)], "convert")
        ]


def test_no_pdf_petal_without_an_office_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(office, "word_installed", lambda: False)
    monkeypatch.setattr(office, "soffice_exe", lambda: None)
    assert "PDF" not in labels("a.docx")


# --- through the real worker pool ------------------------------------------------------------
@needs_word
def test_word_converts_in_a_worker_process(qtbot, tmp_path: Path) -> None:
    from dragshift.engine.jobs import JobManager

    src = make(tmp_path / "doc.docx")
    jm = JobManager()
    try:
        with qtbot.waitSignal(jm.finished, timeout=120_000) as blocker:
            jm.submit("convert.document.pdf", [src])
    finally:
        jm.shutdown()
    result = blocker.args[1]
    assert result.ok, result.message
    assert result.outputs == [tmp_path / "doc.pdf"]
    assert TEXT in pdf_text(tmp_path / "doc.pdf")
