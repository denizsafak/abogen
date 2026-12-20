"""EPUB footnote opt-in across both production ingestion paths."""

from collections.abc import Callable
from pathlib import Path
from zipfile import ZipFile

import pytest

from abogen.book_parser import EpubParser, get_book_parser
from abogen.text_extractor import EpubExtractor, extract_from_path
from abogen.utils import save_config

_EPUB = "http://www.idpf.org/2007/ops"
_XHTML = "http://www.w3.org/1999/xhtml"
_XHTML_START = (
    '<?xml version="1.0" encoding="utf-8"?>'
    f'<html xmlns="{_XHTML}" xmlns:epub="{_EPUB}" xml:lang="en">'
    "<head><title>Chapter</title></head><body>"
)


def _write_epub(path: Path) -> Path:
    def xhtml(body: str) -> str:
        return _XHTML_START + body + "</body></html>"

    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="EPUB/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "EPUB/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:identifier id="id">urn:example:footnotes</dc:identifier>'
            "<dc:title>Book</dc:title><dc:language>en</dc:language>"
            '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
            "</metadata><manifest>"
            '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
            '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="chapter"/></spine></package>',
        )
        archive.writestr(
            "EPUB/nav.xhtml",
            xhtml(
                '<nav epub:type="toc"><h1>Contents</h1><ol>'
                '<li><a href="chapter.xhtml#one">One</a></li>'
                '<li><a href="chapter.xhtml#two">Two</a></li>'
                "</ol></nav>"
            ),
        )
        archive.writestr(
            "EPUB/chapter.xhtml",
            xhtml(
                "<p>Opening words.</p>"
                '<aside epub:type="footnote">Introductory footnote text.</aside>'
                '<h1 id="one">One</h1>'
                '<p>End of paragraph.<a href="#note" epub:type="noteref"><sup>1</sup></a></p>'
                '<aside id="note" epub:type="annotation   footnote">'
                "<p>Marked footnote text.</p>"
                '<aside epub:type="footnote">Nested footnote text.</aside>'
                "</aside><p>Start of next paragraph.</p>"
                "<aside>Unmarked aside text.</aside>"
                '<aside xmlns:other="urn:example" other:type="footnote">Different namespace.</aside>'
                '<aside role="doc-footnote">ARIA-only text.</aside>'
                f'<section xmlns:ops="{_EPUB}">'
                '<aside ops:type="footnote">Aliased footnote text.</aside>'
                '<aside xmlns:ops="urn:example" ops:type="footnote">Rebound namespace.</aside>'
                '</section><h1 id="two">Two</h1><p>第二章。留住正文。</p>'
            ),
        )
    return path


@pytest.fixture
def footnote_book(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        "abogen.utils.get_user_config_path", lambda: tmp_path / "settings.json"
    )
    return _write_epub(tmp_path / "footnotes.epub")


_MARKED = (
    "Introductory footnote text.",
    "Marked footnote text.",
    "Nested footnote text.",
    "Aliased footnote text.",
)


def _assert_narration(text: str, *, skip: bool) -> None:
    for phrase in _MARKED:
        assert (phrase in text) is not skip
    for phrase in (
        "Opening words.",
        "Unmarked aside text.",
        "Different namespace.",
        "Rebound namespace.",
        "ARIA-only text.",
        "第二章。留住正文。",
    ):
        assert phrase in text
    assert text.index("End of paragraph.") < text.index("Start of next paragraph.")
    assert text.index("Start of next paragraph.") < text.index("第二章。留住正文。")
    if skip:
        assert "End of paragraph.\n\nStart of next paragraph." in text


def _desktop_text(path: Path) -> str:
    parser = get_book_parser(str(path))
    texts, _ = parser.process_content()
    return "\n\n".join(texts.values())


@pytest.mark.parametrize(
    "load",
    [_desktop_text, lambda path: extract_from_path(path).combined_text],
    ids=["desktop", "web"],
)
def test_epub_footnotes_can_be_skipped_on_import(
    footnote_book: Path, load: Callable[[Path], str]
) -> None:
    original = footnote_book.read_bytes()
    default = load(footnote_book)
    _assert_narration(default, skip=False)

    save_config({"skip_epub_footnotes": True})
    _assert_narration(load(footnote_book), skip=True)

    save_config({"skip_epub_footnotes": False})
    assert load(footnote_book) == default
    assert footnote_book.read_bytes() == original


def test_epub_footnotes_can_be_skipped_in_spine_fallback(footnote_book: Path) -> None:
    desktop = EpubParser(str(footnote_book), skip_footnotes=True)
    desktop._process_epub_content_spine_fallback()
    _assert_narration("\n\n".join(desktop.content_texts.values()), skip=True)

    web = EpubExtractor(footnote_book, skip_footnotes=True)
    chapters = web._process_spine_fallback()
    _assert_narration("\n\n".join(chapter.text for chapter in chapters), skip=True)
