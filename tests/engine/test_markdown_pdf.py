"""Markdown → PDF (pandoc HTML laid out by PyMuPDF's Story): text, pages, links, images, cancel,
petals. Needs no office suite, so it runs on CI too. Samples are written here at run time.
"""

from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from dragshift.engine import registry
from dragshift.engine.converters import documents
from dragshift.engine.jobs import JobManager
from dragshift.engine.worker import JobContext, final_path, run_job

FUNC = "dragshift.engine.converters.documents:md_to_pdf"
TEXT = "Hello DragShift prints Markdown."
A4 = (595, 842)  # points


def write(path: Path, markdown: str) -> Path:
    path.write_text(markdown, encoding="utf-8")
    return path


def run(src: Path, ctx: JobContext | None = None) -> dict:
    before = src.read_bytes()
    result = run_job(FUNC, [[src]], {}, ctx or JobContext("t"))
    assert src.read_bytes() == before  # CONTRIBUTING.md rule 4
    result["outputs"] = [p.rename(final_path(p)) for p in result["outputs"]]
    return result


def converted(src: Path) -> Path:
    result = run(src)
    assert result["ok"], result["message"]
    (out,) = result["outputs"]
    return out


def text_of(path: Path) -> str:
    with pymupdf.open(path) as doc:
        return " ".join(page.get_text() for page in doc).replace("\n", " ")


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


# --- output ----------------------------------------------------------------------------------
def test_markdown_prints_to_an_a4_pdf_named_after_the_source(tmp_path: Path) -> None:
    src = write(tmp_path / "Q3 notes.md", f"# Heading\n\n{TEXT}\n\n- one\n- two\n")
    out = converted(src)
    assert out == tmp_path / "Q3 notes.pdf"
    with pymupdf.open(out) as doc:
        assert doc.page_count == 1
        assert tuple(round(v) for v in doc[0].rect[2:]) == A4
        assert doc.metadata["title"] == "Q3 notes"
    text = text_of(out)
    assert "Heading" in text and TEXT in text and "one" in text
    assert "#" not in text and "- one" not in text  # rendered, not printed as source


def test_formatting_tables_code_and_accents_come_through(tmp_path: Path) -> None:
    src = write(
        tmp_path / "doc.md",
        "Café **bold** costs 5 €.\n\n| Format | Engine |\n|---|---|\n| MD | pandoc |\n\n"
        "```\nprint('hi')\n```\n",
    )
    text = text_of(converted(src))
    for part in ("Café", "bold", "5 €", "Format", "Engine", "pandoc", "print('hi')"):
        assert part in text
    assert "**" not in text and "|" not in text and "```" not in text


def test_a_long_document_flows_onto_more_pages(tmp_path: Path) -> None:
    src = write(tmp_path / "long.md", "\n\n".join(f"Paragraph {i}." for i in range(300)))
    out = converted(src)
    with pymupdf.open(out) as doc:
        assert doc.page_count > 3
    assert "Paragraph 0." in text_of(out) and "Paragraph 299." in text_of(out)


def test_links_stay_clickable(tmp_path: Path) -> None:
    src = write(tmp_path / "doc.md", "See [the site](https://example.com/page).\n")
    with pymupdf.open(converted(src)) as doc:
        links = doc[0].get_links()  # MuPDF makes one link box per word and space, side by side
    assert links and {link["uri"] for link in links} == {"https://example.com/page"}


def test_local_images_are_embedded(tmp_path: Path) -> None:
    Image.new("RGB", (400, 200), (200, 30, 30)).save(tmp_path / "chart.png")
    src = write(tmp_path / "doc.md", f"{TEXT}\n\n![a chart](chart.png)\n")
    with pymupdf.open(converted(src)) as doc:
        assert len(doc[0].get_images()) == 1


def test_an_image_wider_than_the_page_is_scaled_to_fit(tmp_path: Path) -> None:
    Image.new("RGB", (4000, 500), (30, 30, 200)).save(tmp_path / "wide.png")
    src = write(tmp_path / "doc.md", "![wide](wide.png)\n")
    with pymupdf.open(converted(src)) as doc:
        page = doc[0]
        (box,) = page.get_image_rects(page.get_images()[0][0])
        assert box.x1 <= page.rect.width - documents.MARGIN_PT + 1


def test_remote_and_missing_images_do_not_stop_the_job(tmp_path: Path) -> None:
    src = write(
        tmp_path / "doc.md", f"{TEXT}\n\n![r](https://example.com/x.png)\n\n![m](missing.png)\n"
    )
    assert TEXT in text_of(converted(src))  # MuPDF has no network access: nothing is fetched


def test_an_empty_file_gives_a_blank_page(tmp_path: Path) -> None:
    out = converted(write(tmp_path / "empty.md", ""))
    with pymupdf.open(out) as doc:
        assert doc.page_count == 1


# --- cancel ----------------------------------------------------------------------------------
def test_cancel_before_pandoc_leaves_nothing(tmp_path: Path) -> None:
    src = write(tmp_path / "doc.md", TEXT)
    result = run(src, JobContext("t", None, {"t"}))
    assert result["message"] == "Cancelled"
    assert names(tmp_path) == ["doc.md"]


def test_cancel_while_laying_out_pages_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flags: set[str] = set()
    real_run = documents.run

    def run_then_cancel(*args: object, **kwargs: object) -> bool:
        done = real_run(*args, **kwargs)
        flags.add("t")  # pandoc is done: the cancel lands in the page layout
        return done

    monkeypatch.setattr(documents, "run", run_then_cancel)
    src = write(tmp_path / "long.md", "\n\n".join(f"Paragraph {i}." for i in range(300)))
    result = run(src, JobContext("t", None, flags))
    assert result["message"] == "Cancelled"
    assert names(tmp_path) == ["long.md"]


# --- petals ----------------------------------------------------------------------------------
def labels(*names: str) -> list[str]:
    return [o.label for o in registry.ops_for([Path(n) for n in names], "convert")]


def test_pdf_is_the_second_petal_for_markdown_only() -> None:
    assert labels("a.md") == ["DOCX", "PDF", "TXT", "HTML", "EPUB", "ODT", "RTF"]
    assert labels("a.md", "b.MD")[:2] == ["DOCX", "PDF"]
    assert registry.ops_for([Path("a.md")], "convert")[1].id == "convert.markdown.pdf"
    for other in ("a.txt", "a.html", "a.epub"):
        assert "convert.markdown.pdf" not in [
            o.id for o in registry.ops_for([Path(other)], "convert")
        ]
    assert "PDF" not in labels("a.md", "b.txt")  # every file must be Markdown


# --- through the real worker pool ------------------------------------------------------------
@pytest.fixture
def jm(qtbot) -> Iterator[JobManager]:
    manager = JobManager()
    yield manager
    manager.shutdown()


def test_converts_in_a_worker_process(qtbot, jm: JobManager, tmp_path: Path) -> None:
    src = write(tmp_path / "doc.md", f"# Heading\n\n{TEXT}\n")
    with qtbot.waitSignal(jm.finished, timeout=120_000) as blocker:
        jm.submit("convert.markdown.pdf", [src])
    result = blocker.args[1]
    assert result.ok, result.message
    assert result.outputs == [tmp_path / "doc.pdf"]
    assert TEXT in text_of(tmp_path / "doc.pdf")
