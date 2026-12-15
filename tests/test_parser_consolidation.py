"""Regression tests for consolidated book and subtitle parsing cores."""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

import fitz
import pytest
from ebooklib import epub

import abogen.domain.subtitle_utils as subtitle_utils
from abogen.pyqt.book_parser import get_book_parser
from abogen.domain.subtitle_parser import parse_subtitle_content
from abogen.domain.text_extractor import extract_from_path


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Book extraction equivalence between text_extractor and book_parser adapters
# ---------------------------------------------------------------------------


def test_pdf_parser_paths_share_extraction_results(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((50, 50), "First page text")
    page2 = doc.new_page()
    page2.insert_text((50, 50), "Second page text")
    doc.set_toc([[1, "Chapter One", 1], [1, "Chapter Two", 2]])
    doc.save(str(pdf_path))
    doc.close()

    extraction = extract_from_path(pdf_path)
    parser = get_book_parser(str(pdf_path))
    try:
        parser.process_content()
        legacy_texts = [
            parser.content_texts[f"page_{page_number}"]
            for page_number in range(1, len(parser.pdf_doc) + 1)
        ]
    finally:
        parser.close()

    modern_texts = [chapter.text for chapter in extraction.chapters]
    assert len(modern_texts) == len(legacy_texts) == 2
    for modern_text, legacy_text in zip(modern_texts, legacy_texts):
        assert _normalize_whitespace(modern_text) == _normalize_whitespace(
            legacy_text
        )


def test_markdown_parser_paths_share_extraction_results(tmp_path: Path) -> None:
    md_path = tmp_path / "sample.md"
    md_path.write_text(
        "# Chapter One\n\nFirst section text.\n\n"
        "# Chapter Two\n\nSecond section text.\n",
        encoding="utf-8",
    )

    extraction = extract_from_path(md_path)
    parser = get_book_parser(str(md_path))
    try:
        parser.process_content()
        legacy_chapters = parser.get_chapters()
        legacy_texts = {
            title: parser.content_texts[src]
            for src, title in legacy_chapters
        }
    finally:
        parser.close()

    assert [chapter.title for chapter in extraction.chapters] == [
        "Chapter One",
        "Chapter Two",
    ]
    for chapter in extraction.chapters:
        legacy_text = legacy_texts[chapter.title]
        assert _normalize_whitespace(chapter.text) in _normalize_whitespace(
            legacy_text
        )


def _write_sliced_epub(path: Path) -> None:
    book = epub.EpubBook()
    book.set_identifier("consolidation-test")
    book.set_title("Consolidation Test")
    book.set_language("en")
    book.add_author("Tester")

    content = """
    <html><body>
        <h1 id="chap1">Chapter 1</h1>
        <p>Text for chapter 1.</p>
        <h1 id="chap2">Chapter 2</h1>
        <p>Text for chapter 2.</p>
    </body></html>
    """
    c1 = epub.EpubHtml(title="Full Content", file_name="content.xhtml", lang="en")
    c1.content = content
    book.add_item(c1)

    nav_html = """
    <nav epub:type="toc" id="toc">
        <ol>
            <li><a href="content.xhtml#chap1">Chapter 1</a></li>
            <li><a href="content.xhtml#chap2">Chapter 2</a></li>
        </ol>
    </nav>
    """
    nav = epub.EpubHtml(title="Nav", file_name="nav.xhtml")
    nav.content = nav_html
    book.add_item(nav)
    book.spine = [nav, c1]
    epub.write_epub(str(path), book)

    # Remove the dangling NCX reference the same way the parser tests do.
    with zipfile.ZipFile(path, "r") as zin:
        opf_content = zin.read("EPUB/content.opf").decode("utf-8")
        patched = 'toc="ncx"' in opf_content
        if patched:
            opf_content = opf_content.replace('toc="ncx"', "")
            temp_path = path.with_suffix(".temp")
            with zipfile.ZipFile(temp_path, "w") as zout:
                for item in zin.infolist():
                    if item.filename == "EPUB/content.opf":
                        zout.writestr(item, opf_content)
                    else:
                        zout.writestr(item, zin.read(item.filename))
    if patched:
        shutil.move(str(path.with_suffix(".temp")), str(path))


def test_epub_parser_paths_share_nav_slicing_results(tmp_path: Path) -> None:
    epub_path = tmp_path / "sample.epub"
    _write_sliced_epub(epub_path)

    extraction = extract_from_path(epub_path)
    parser = get_book_parser(str(epub_path))
    try:
        parser.process_content()
        legacy_chapters = parser.get_chapters()
        legacy_by_title = {
            title: parser.content_texts[src]
            for src, title in legacy_chapters
            if title in {"Chapter 1", "Chapter 2"}
        }
    finally:
        parser.close()

    modern_by_title = {chapter.title: chapter.text for chapter in extraction.chapters}
    assert {"Chapter 1", "Chapter 2"}.issubset(modern_by_title)
    for title in ("Chapter 1", "Chapter 2"):
        assert _normalize_whitespace(modern_by_title[title]) == _normalize_whitespace(
            legacy_by_title[title]
        )


# ---------------------------------------------------------------------------
# Subtitle parsing equivalence and delegation
# ---------------------------------------------------------------------------

SUBTITLE_CASES = [
    (
        ".srt",
        "parse_srt_file",
        "1\n00:00:01,000 --> 00:00:03,000\nHello world.\n\n"
        "2\n00:00:04,500 --> 00:00:06,000\nSecond line.\n",
    ),
    (
        ".vtt",
        "parse_vtt_file",
        "WEBVTT\n\nNOTE\nignored comment\n\n"
        "00:01.000 --> 00:03.000\nHello world.\n\n"
        "00:00:04.000 --> 00:00:06.000\nSecond line.\n",
    ),
    (
        ".ass",
        "parse_ass_file",
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,"
        "{\\kf50}Hello {\\kf40}world!\n",
    ),
]


@pytest.mark.parametrize("ext,utility_name,content", SUBTITLE_CASES)
def test_subtitle_reader_and_audio_parsers_match(
    tmp_path: Path, ext: str, utility_name: str, content: str
) -> None:
    path = tmp_path / f"sample{ext}"
    path.write_text(content, encoding="utf-8")

    reader_cues = parse_subtitle_content(content, ext)
    audio_entries = getattr(subtitle_utils, utility_name)(str(path))

    assert len(reader_cues) == len(audio_entries)
    for cue, (start, end, text) in zip(reader_cues, audio_entries):
        assert cue["start"] == start
        assert cue["end"] == end
        assert _normalize_whitespace(cue["text"]) == _normalize_whitespace(text)


@pytest.mark.parametrize("ext,utility_name,content", SUBTITLE_CASES)
def test_subtitle_utils_delegates_to_domain_parser(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ext: str,
    utility_name: str,
    content: str,
) -> None:
    path = tmp_path / f"delegated{ext}"
    path.write_text(content, encoding="utf-8")
    calls = []
    expected = [(0.0, 1.0, "sentinel")]

    def fake_parse(subtitle_content, suffix, *, clean_marker=None):
        calls.append((subtitle_content, suffix, clean_marker))
        return expected

    monkeypatch.setattr(
        "abogen.domain.subtitle_utils.parse_subtitle_entries", fake_parse
    )
    assert getattr(subtitle_utils, utility_name)(str(path)) == expected
    assert calls == [(content, ext, subtitle_utils.clean_subtitle_text)]


def test_subtitle_marker_cleanup_preserved(tmp_path: Path) -> None:
    ass = tmp_path / "markers.ass"
    ass.write_text(
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,"
        "<<CHAPTER_MARKER:One>>Hello <<VOICE:af_heart>>world.\n",
        encoding="utf-8",
    )
    entries = subtitle_utils.parse_ass_file(str(ass))
    assert entries == [(1.0, 3.0, "Hello world.")]
