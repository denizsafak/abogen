from __future__ import annotations

import datetime
import itertools
import logging
import mimetypes
import re
import textwrap
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, cast

import ebooklib  # type: ignore[import]
import fitz  # type: ignore[import]
import markdown  # type: ignore[import]
from bs4 import BeautifulSoup, NavigableString  # type: ignore[import]
from ebooklib import epub  # type: ignore[import]

from abogen.utils import clean_text, detect_encoding
from abogen.domain.text_utils import calculate_text_length, prepare_soup_block_breaks

logger = logging.getLogger(__name__)

METADATA_PATTERN = re.compile(r"<<METADATA_([A-Z_]+):(.*?)>>", re.DOTALL)
CHAPTER_PATTERN = re.compile(r"<<CHAPTER_MARKER:(.*?)>>", re.IGNORECASE)
METADATA_KEY_MAP: Dict[str, str] = {
    "TITLE": "title",
    "ARTIST": "artist",
    "ALBUM": "album",
    "YEAR": "year",
    "ALBUM_ARTIST": "album_artist",
    "ALBUMARTIST": "album_artist",
    "COMPOSER": "composer",
    "GENRE": "genre",
    "DATE": "date",
    "PUBLISHER": "publisher",
    "COMMENT": "comment",
    "LANGUAGE": "language",
}


@dataclass
class ExtractedChapter:
    title: str
    text: str

    @property
    def characters(self) -> int:
        return calculate_text_length(self.text)


@dataclass
class ExtractionResult:
    chapters: List[ExtractedChapter]
    metadata: Dict[str, str] = field(default_factory=dict)
    cover_image: Optional[bytes] = None
    cover_mime: Optional[str] = None

    @property
    def combined_text(self) -> str:
        return "\n\n".join(chapter.text for chapter in self.chapters)

    @property
    def total_characters(self) -> int:
        return sum(chapter.characters for chapter in self.chapters)


@dataclass
class MetadataSource:
    title: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    description: Optional[str] = None
    publisher: Optional[str] = None
    publication_year: Optional[str] = None
    language: Optional[str] = None
    series: Optional[str] = None
    series_index: Optional[str] = None


@dataclass
class NavEntry:
    src: str
    title: str
    doc_href: str
    position: int
    doc_order: int


@dataclass
class PdfPage:
    number: int
    text: str


@dataclass
class PdfDocumentData:
    pages: List[PdfPage]
    toc: List[Any]
    metadata_source: MetadataSource


@dataclass
class MarkdownSection:
    header_id: str
    title: str
    text: str


@dataclass
class MarkdownDocument:
    metadata: MetadataSource
    text: str
    body_text: str
    html: str
    toc_tokens: List[dict]
    headers: List[dict]
    nav_tree: List[dict]
    sections: List[MarkdownSection]


@dataclass
class EpubSpineText:
    index: int
    href: str
    html: str
    text: str


@dataclass
class EpubNavigationData:
    spine_docs: List[str]
    spine_pos: Dict[str, int]
    doc_order: Dict[str, int]
    doc_order_decoded: Dict[str, int]
    doc_content: Dict[str, str]
    ordered_entries: List[NavEntry]
    nav_tree: List[dict]
    slices: List[Tuple[NavEntry, str]]


def extract_from_path(path: Path) -> ExtractionResult:
    suffix = path.suffix.lower()
    if suffix == ".txt":
        return _extract_plaintext(path)
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix in {".md", ".markdown"}:
        return _extract_markdown(path)
    if suffix == ".epub":
        return _extract_epub(path)
    raise ValueError(f"Unsupported input type: {suffix}")


def _extract_plaintext(path: Path) -> ExtractionResult:
    encoding = detect_encoding(str(path))
    raw = path.read_text(encoding=encoding, errors="replace")
    return _extract_from_string(raw, default_title=path.stem)


def _extract_from_string(raw: str, default_title: str) -> ExtractionResult:
    raw_metadata, body = _strip_metadata(raw)
    chapters = _split_chapters(body, default_title)
    normalized_tags = _normalize_metadata_keys(raw_metadata)
    chapter_count = len(chapters)
    artist_value = normalized_tags.get("artist")
    authors = (
        [name.strip() for name in artist_value.split(",") if name.strip()]
        if artist_value
        else []
    )
    metadata_source = MetadataSource(
        title=normalized_tags.get("title") or default_title,
        authors=authors,
        publication_year=normalized_tags.get("year"),
    )
    metadata = _build_metadata_payload(
        metadata_source, chapter_count, "text", default_title
    )
    metadata.update(normalized_tags)
    if not chapters:
        chapters = [ExtractedChapter(title=default_title, text="")]
    return ExtractionResult(chapters=chapters, metadata=metadata)


def _strip_metadata(content: str) -> Tuple[Dict[str, str], str]:
    metadata: Dict[str, str] = {}

    def _replacer(match: re.Match) -> str:
        key = match.group(1).strip().upper()
        value = match.group(2).strip()
        if value:
            metadata[key] = value
        return ""

    stripped = METADATA_PATTERN.sub(_replacer, content)
    return metadata, stripped


def _split_chapters(content: str, default_title: str) -> List[ExtractedChapter]:
    matches = list(CHAPTER_PATTERN.finditer(content))
    if not matches:
        cleaned = clean_text(content)
        return [ExtractedChapter(title=default_title, text=cleaned)]

    chapters: List[ExtractedChapter] = []
    last_index = 0
    current_title = default_title

    for match in matches:
        segment = content[last_index : match.start()]
        if segment.strip():
            chapters.append(
                ExtractedChapter(title=current_title, text=clean_text(segment))
            )
        current_title = match.group(1).strip() or default_title
        last_index = match.end()

    tail = content[last_index:]
    if tail.strip():
        chapters.append(ExtractedChapter(title=current_title, text=clean_text(tail)))

    return chapters


def _normalize_metadata_keys(metadata: Dict[str, str]) -> Dict[str, str]:
    normalized: Dict[str, str] = {}
    for key, value in metadata.items():
        if not value:
            continue
        mapped = METADATA_KEY_MAP.get(key.upper(), key.lower())
        normalized[mapped] = value
    return normalized


def _build_metadata_payload(
    metadata_source: MetadataSource,
    chapter_count: int,
    file_type: str,
    default_title: str,
) -> Dict[str, str]:
    now_year = str(datetime.datetime.now().year)
    title = metadata_source.title.strip() if metadata_source.title else default_title
    if not title:
        title = default_title
    authors = [author for author in metadata_source.authors if author.strip()]
    if not authors:
        authors = ["Unknown"]
    authors_text = ", ".join(authors)
    if chapter_count <= 0:
        chapter_count = 1
    chapter_label = "Chapters" if file_type in {"epub", "markdown"} else "Pages"
    metadata = {
        "TITLE": title,
        "ARTIST": authors_text,
        "ALBUM": title,
        "YEAR": metadata_source.publication_year or now_year,
        "ALBUM_ARTIST": authors_text,
        "COMPOSER": authors_text,
        "GENRE": "Audiobook",
        "CHAPTER_COUNT": str(chapter_count),
    }
    if metadata_source.publisher:
        metadata["PUBLISHER"] = metadata_source.publisher
    if metadata_source.description:
        metadata["COMMENT"] = metadata_source.description
    if metadata_source.language:
        metadata["LANGUAGE"] = metadata_source.language
    normalized = _normalize_metadata_keys(metadata)
    # Ensure chapter_count survives normalization even if upstream metadata provided it
    normalized.setdefault("chapter_count", str(chapter_count))
    return normalized


_PDF_BULLET_GLYPHS = r"\uE000-\uF8FF\u2022\u25CF\u25AA\u25E6\u25A0\u2023\u2043"
_PDF_LEADING_BULLET_RE = re.compile(rf"^\s*[{_PDF_BULLET_GLYPHS}]+(?:\s*|\t+)")
_PDF_STRAY_CTRL_RE = re.compile(r"[\uE000-\uF8FF\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200d\ufeff]")
_PDF_HYPHEN_WRAP_RE = re.compile(r"([A-Za-z])-\n([a-z])")
_PDF_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+[A-Z]")


def _normalize_pdf_layout(raw: str) -> str:
    """Normalize PDF page layout before general cleaning.

    Converts Private Use Area and typographic bullet glyphs to a canonical
    bullet prefix, strips stray control glyphs, merges orphan bullet lines and
    hyphenated wraps, and preserves paragraph/bullet/heading boundaries while
    re-joining mid-sentence wrapped lines.
    """
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _PDF_HYPHEN_WRAP_RE.sub(r"\1\2", text)

    normalized_lines: List[str] = []
    for line in text.split("\n"):
        if _PDF_LEADING_BULLET_RE.match(line):
            rest = _PDF_LEADING_BULLET_RE.sub("", line).strip()
            rest = _PDF_STRAY_CTRL_RE.sub("", rest).strip()
            normalized_lines.append(f"\u2022 {rest}" if rest else "\u2022")
        else:
            cleaned_line = _PDF_STRAY_CTRL_RE.sub("", line)
            cleaned_line = re.sub(r"[^\S\n]+", " ", cleaned_line).strip()
            normalized_lines.append(cleaned_line)

    merged_lines: List[str] = []
    idx = 0
    total = len(normalized_lines)
    while idx < total:
        line = normalized_lines[idx]
        if line == "\u2022":
            look = idx + 1
            while look < total and not normalized_lines[look]:
                look += 1
            if look < total:
                next_line = normalized_lines[look]
                if next_line.startswith("\u2022"):
                    merged_lines.append(line)
                    idx += 1
                    continue
                merged_lines.append(f"\u2022 {next_line}")
                idx = look + 1
                continue
        merged_lines.append(line)
        idx += 1

    paragraphs: List[str] = []
    current: List[str] = []

    def _flush() -> None:
        if current:
            paragraphs.append(" ".join(current))
            current.clear()

    for line in merged_lines:
        if not line:
            _flush()
            continue
        is_bullet = line.startswith("\u2022 ")
        is_heading = bool(_PDF_NUMBERED_HEADING_RE.match(line))
        if is_bullet or is_heading:
            _flush()
            current.append(line)
            if is_heading and len(line) <= 80 and not line.endswith((".", "!", "?", "…")):
                _flush()
            continue
        if current and current[-1].endswith(":"):
            _flush()
        current.append(line)
    _flush()

    return "\n\n".join(paragraphs)


def _clean_pdf_text(
    text: str,
    *,
    cleaner: Callable[[str], str] = clean_text,
    strip: bool = True,
) -> str:
    layout = _normalize_pdf_layout(text)
    cleaned = cleaner(layout)
    cleaned = re.sub(r"\[\s*\d+\s*\]", "", cleaned)
    cleaned = re.sub(r"^\s*\d+\s*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+\d+\s*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+[-–—]\s*\d+\s*[-–—]?\s*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() if strip else cleaned


def _collect_pdf_metadata(document: fitz.Document) -> MetadataSource:
    metadata = MetadataSource()
    info = document.metadata or {}
    if info.get("title"):
        metadata.title = info["title"]
    if info.get("author"):
        metadata.authors = [info["author"]]
    if info.get("subject"):
        metadata.description = info["subject"]
    if info.get("keywords"):
        keywords = info["keywords"]
        if metadata.description:
            metadata.description = f"{metadata.description}\n\nKeywords: {keywords}"
        else:
            metadata.description = f"Keywords: {keywords}"
    if info.get("creator"):
        metadata.publisher = info["creator"]
    for key in ("creationDate", "modDate"):
        value = info.get(key)
        if not value:
            continue
        match = re.search(r"D:(\d{4})", value)
        if match:
            metadata.publication_year = match.group(1)
            break
    return metadata


def extract_pdf_document(
    document: fitz.Document,
    *,
    cleaner: Callable[[str], str] = clean_text,
    strip_pages: bool = True,
) -> PdfDocumentData:
    """Extract every PDF page, its metadata, and its table of contents."""
    metadata_source = _collect_pdf_metadata(document)
    pages: List[PdfPage] = []
    iterable_pages = cast(Iterable[fitz.Page], document)
    for index, page in enumerate(iterable_pages):
        page_obj = cast(Any, page)
        pages.append(
            PdfPage(
                number=index + 1,
                text=_clean_pdf_text(
                    page_obj.get_text(), cleaner=cleaner, strip=strip_pages
                ),
            )
        )
    toc = list(document.get_toc())
    return PdfDocumentData(pages=pages, toc=toc, metadata_source=metadata_source)


def pdf_page_title(page_index: int, text: str) -> str:
    title = f"Page {page_index + 1}"
    if text:
        first_line = text.split("\n", 1)[0].strip()
        if first_line and len(first_line) < 100:
            title += f" - {first_line}"
    return title


def build_pdf_navigation(page_texts: List[str], toc: List[Any]) -> List[dict]:
    """Build the navigation tree shared by PDF parsers.

    When no TOC exists, all pages are grouped below a single "Pages" node.
    Otherwise TOC bookmarks form the tree and unbookmarked pages are attached
    to the most recent bookmark.
    """
    if not toc:
        pages_node = {
            "title": "Pages",
            "src": None,
            "children": [],
            "has_content": False,
        }
        for page_index, text in enumerate(page_texts):
            pages_node["children"].append(
                {
                    "title": pdf_page_title(page_index, text),
                    "src": f"page_{page_index + 1}",
                    "children": [],
                    "has_content": True,
                }
            )
        return [pages_node]

    bookmarks = []
    for entry in toc:
        lvl, title, page = entry[:3]
        if isinstance(page, int):
            page_idx = page - 1
        else:
            page_idx = -1
        if page_idx >= 0:
            bookmarks.append({"level": lvl, "title": title, "page": page_idx})

    root_children: List[dict] = []
    stack: List[Tuple[int, List[dict]]] = [(0, root_children)]
    processed_nodes: List[Tuple[int, dict]] = []

    for bookmark in bookmarks:
        node = {
            "title": bookmark["title"],
            "src": f"page_{bookmark['page'] + 1}",
            "children": [],
            "has_content": True,
        }
        level = bookmark["level"]
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_list = stack[-1][1]
        parent_list.append(node)
        stack.append((level, node["children"]))
        processed_nodes.append((bookmark["page"], node))

    bookmarks_by_page: Dict[int, List[dict]] = {}
    for page_index, node in processed_nodes:
        bookmarks_by_page.setdefault(page_index, []).append(node)

    current_node: Optional[dict] = None
    for page_index in range(len(page_texts)):
        page_id = f"page_{page_index + 1}"
        if page_index in bookmarks_by_page:
            current_node = bookmarks_by_page[page_index][-1]
            continue
        page_node = {
            "title": pdf_page_title(page_index, page_texts[page_index]),
            "src": page_id,
            "children": [],
            "has_content": True,
        }
        if current_node:
            current_node["children"].append(page_node)
        else:
            root_children.append(page_node)
    return root_children


def _extract_pdf(path: Path) -> ExtractionResult:
    with fitz.open(str(path)) as document:
        data = extract_pdf_document(document)
    chapters: List[ExtractedChapter] = []
    for page in data.pages:
        if not page.text:
            continue
        chapters.append(ExtractedChapter(title=f"Page {page.number}", text=page.text))
    if not chapters:
        chapters.append(ExtractedChapter(title=path.stem, text=""))
    metadata = _build_metadata_payload(
        data.metadata_source, len(chapters), "pdf", path.stem
    )
    return ExtractionResult(chapters=chapters, metadata=metadata)


def markdown_toc_to_nav(toc_tokens: List[dict]) -> List[dict]:
    nav_nodes: List[dict] = []
    for token in toc_tokens:
        nav_nodes.append(
            {
                "title": token["name"],
                "src": token["id"],
                "children": markdown_toc_to_nav(token.get("children", [])),
                "has_content": True,
            }
        )
    return nav_nodes


def parse_markdown_document(
    raw: str,
    default_title: str = "",
    *,
    cleaner: Callable[[str], str] = clean_text,
    strip_frontmatter: bool = True,
) -> MarkdownDocument:
    """Parse Markdown once into HTML, TOC data, navigation, and sections."""
    metadata = MetadataSource()
    text = textwrap.dedent(raw)
    frontmatter_match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if frontmatter_match:
        _parse_markdown_frontmatter(frontmatter_match.group(1), metadata)
        text_body = (
            text[frontmatter_match.end() :] if strip_frontmatter else text
        )
    else:
        text_body = text

    md = markdown.Markdown(extensions=["toc", "fenced_code"])
    html = md.convert(text_body)
    toc_tokens = getattr(md, "toc_tokens", None) or []
    nav_tree = markdown_toc_to_nav(toc_tokens)

    headers: List[dict] = []

    def _flatten_tokens(tokens: List[dict]) -> None:
        for token in tokens:
            headers.append(token)
            if token.get("children"):
                _flatten_tokens(token["children"])

    _flatten_tokens(toc_tokens)

    header_positions: List[Tuple[str, int, str]] = []
    for header in headers:
        header_id = header.get("id")
        if not header_id:
            continue
        id_pattern = f'id="{header_id}"'
        pos = html.find(id_pattern)
        if pos == -1:
            continue
        tag_start = html.rfind("<", 0, pos)
        name = str(header.get("name", header_id))
        header_positions.append((header_id, tag_start, name))

    header_positions.sort(key=lambda item: item[1])

    sections: List[MarkdownSection] = []
    for index, (header_id, start, name) in enumerate(header_positions):
        end = (
            header_positions[index + 1][1]
            if index + 1 < len(header_positions)
            else len(html)
        )
        section_html = html[start:end]
        section_soup = BeautifulSoup(section_html, "html.parser")
        header_tag = section_soup.find(attrs={"id": header_id})
        if header_tag:
            header_tag.decompose()
        prepare_soup_block_breaks(section_soup)
        section_text = cleaner(section_soup.get_text()).strip()
        sections.append(
            MarkdownSection(header_id=header_id, title=name, text=section_text)
        )

    return MarkdownDocument(
        metadata=metadata,
        text=text,
        body_text=text_body,
        html=html,
        toc_tokens=toc_tokens,
        headers=headers,
        nav_tree=nav_tree,
        sections=sections,
    )


def _parse_markdown(
    raw: str, default_title: str
) -> Tuple[MetadataSource, List[ExtractedChapter]]:
    document = parse_markdown_document(
        raw, default_title, cleaner=clean_text, strip_frontmatter=True
    )
    metadata = document.metadata
    if not document.toc_tokens:
        cleaned = clean_text(document.body_text)
        title = metadata.title or default_title
        chapters = [ExtractedChapter(title=title, text=cleaned)] if cleaned else []
        return metadata, chapters

    chapters = [
        ExtractedChapter(title=section.title.strip(), text=section.text)
        for section in document.sections
        if section.text
    ]

    if not metadata.title:
        first_h1 = next(
            (
                header
                for header in document.headers
                if header.get("level") == 1 and header.get("name")
            ),
            None,
        )
        if first_h1:
            metadata.title = str(first_h1["name"])

    return metadata, chapters


def _extract_markdown(path: Path) -> ExtractionResult:
    encoding = detect_encoding(str(path))
    raw = path.read_text(encoding=encoding, errors="replace")
    metadata_source, chapters = _parse_markdown(raw, path.stem)
    if not chapters:
        chapters = [
            ExtractedChapter(
                title=metadata_source.title or path.stem, text=clean_text(raw)
            )
        ]
    metadata = _build_metadata_payload(
        metadata_source, len(chapters), "markdown", path.stem
    )
    return ExtractionResult(chapters=chapters, metadata=metadata)


def _parse_markdown_frontmatter(frontmatter: str, metadata: MetadataSource) -> None:
    title_match = re.search(
        r"^title:\s*(.+)$", frontmatter, re.MULTILINE | re.IGNORECASE
    )
    if title_match:
        metadata.title = title_match.group(1).strip().strip("\"'")

    author_match = re.search(
        r"^author:\s*(.+)$", frontmatter, re.MULTILINE | re.IGNORECASE
    )
    if author_match:
        metadata.authors = [author_match.group(1).strip().strip("\"'")]

    desc_match = re.search(
        r"^description:\s*(.+)$", frontmatter, re.MULTILINE | re.IGNORECASE
    )
    if desc_match:
        metadata.description = desc_match.group(1).strip().strip("\"'")

    date_match = re.search(r"^date:\s*(.+)$", frontmatter, re.MULTILINE | re.IGNORECASE)
    if date_match:
        date_str = date_match.group(1).strip().strip("\"'")
        year_match = re.search(r"\b(19|20)\d{2}\b", date_str)
        if year_match:
            metadata.publication_year = year_match.group(0)


def load_epub_book(path: Path | str, *, recover_missing: bool = False):
    from abogen.utils import validate_epub_archive

    validate_epub_archive(path)
    try:
        return epub.read_epub(str(path))
    except KeyError as exc:
        if not recover_missing:
            raise
        logger.warning(
            "EPUB missing referenced file: %s. Attempting to patch.", exc
        )
        reader_class = epub.EpubReader
        original_read_file = reader_class.read_file

        def safe_read_file(reader, name):
            try:
                return original_read_file(reader, name)
            except KeyError:
                logger.warning("Missing file in EPUB: %s. Returning empty bytes.", name)
                return b""

        reader_class.read_file = safe_read_file
        try:
            return epub.read_epub(str(path))
        finally:
            reader_class.read_file = original_read_file


def collect_epub_metadata(book) -> MetadataSource:
    metadata = MetadataSource()
    try:
        title_items = book.get_metadata("DC", "title")
        if title_items:
            metadata.title = title_items[0][0]
    except Exception as exc:
        logger.debug("Failed to extract EPUB title metadata: %s", exc)

    try:
        author_items = book.get_metadata("DC", "creator")
        if author_items:
            metadata.authors = [
                author[0] for author in author_items if author and author[0]
            ]
    except Exception as exc:
        logger.debug("Failed to extract EPUB author metadata: %s", exc)

    try:
        desc_items = book.get_metadata("DC", "description")
        if desc_items:
            metadata.description = desc_items[0][0]
    except Exception as exc:
        logger.debug("Failed to extract EPUB description metadata: %s", exc)

    try:
        publisher_items = book.get_metadata("DC", "publisher")
        if publisher_items:
            metadata.publisher = publisher_items[0][0]
    except Exception as exc:
        logger.debug("Failed to extract EPUB publisher metadata: %s", exc)

    try:
        date_items = book.get_metadata("DC", "date")
        if date_items:
            date_str = date_items[0][0]
            year_match = re.search(r"\b(19|20)\d{2}\b", date_str)
            metadata.publication_year = (
                year_match.group(0) if year_match else date_str
            )
    except Exception as exc:
        logger.debug("Failed to extract EPUB publication year metadata: %s", exc)

    try:
        language_items = book.get_metadata("DC", "language")
        if language_items:
            metadata.language = language_items[0][0]
    except Exception as exc:
        logger.debug("Failed to extract EPUB language metadata: %s", exc)

    # Series metadata (best-effort). Common sources:
    # - Calibre embeds OPF meta tags: <meta name="calibre:series" content="..." />
    # - EPUB3 collections via: <meta property="belongs-to-collection">...</meta>
    try:
        meta_items = book.get_metadata("OPF", "meta")
    except Exception as exc:
        logger.debug("Failed to extract EPUB OPF meta tags: %s", exc)
        meta_items = []

    series_name: Optional[str] = None
    series_index: Optional[str] = None
    for value, attrs in meta_items or []:
        attrs_dict = attrs or {}
        name = str(attrs_dict.get("name") or "").strip().casefold()
        prop = str(attrs_dict.get("property") or "").strip().casefold()
        content = attrs_dict.get("content")
        candidate = content if content is not None else value
        candidate_text = str(candidate or "").strip()
        if not candidate_text:
            continue

        if name in {"calibre:series", "series"} and series_name is None:
            series_name = candidate_text
            continue
        if (
            name
            in {
                "calibre:series_index",
                "calibre:seriesindex",
                "series_index",
                "seriesindex",
            }
            and series_index is None
        ):
            series_index = candidate_text
            continue

        if prop.endswith("belongs-to-collection") and series_name is None:
            series_name = candidate_text
            continue

    metadata.series = series_name
    metadata.series_index = series_index
    return metadata


def find_epub_nav_item(
    book,
    *,
    include_nav_properties: bool = False,
    validate_heuristic_nav: bool = False,
) -> Tuple[Optional[epub.EpubItem], Optional[str]]:
    nav_item: Optional[epub.EpubItem] = None
    nav_type: Optional[str] = None

    nav_items = list(book.get_items_of_type(ebooklib.ITEM_NAVIGATION))
    if not nav_items and include_nav_properties:
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            if (
                hasattr(item, "get_type")
                and item.get_type() == ebooklib.ITEM_DOCUMENT
            ):
                props = getattr(item, "properties", [])
                if "nav" in props:
                    nav_items.append(item)

    if nav_items:
        preferred = next(
            (
                item
                for item in nav_items
                if "nav" in item.get_name().lower()
                and item.get_name().lower().endswith((".xhtml", ".html"))
            ),
            None,
        )
        if preferred:
            nav_item = preferred
            nav_type = "html"
        else:
            html_nav = next(
                (
                    item
                    for item in nav_items
                    if item.get_name().lower().endswith((".xhtml", ".html"))
                ),
                None,
            )
            if html_nav:
                nav_item = html_nav
                nav_type = "html"

    if not nav_item and nav_items:
        ncx_candidate = next(
            (
                item
                for item in nav_items
                if item.get_name().lower().endswith(".ncx")
            ),
            None,
        )
        if ncx_candidate:
            nav_item = ncx_candidate
            nav_type = "ncx"

    if not nav_item:
        ncx_constant = getattr(epub, "ITEM_NCX", None)
        if ncx_constant is not None:
            ncx_items = list(book.get_items_of_type(ncx_constant))
            if ncx_items:
                nav_item = ncx_items[0]
                nav_type = "ncx"

    if not nav_item:
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            try:
                html_content = item.get_content().decode("utf-8", errors="ignore")
            except Exception:
                continue
            if "<nav" in html_content and 'epub:type="toc"' in html_content:
                if validate_heuristic_nav:
                    soup = BeautifulSoup(html_content, "html.parser")
                    if not soup.find("nav", attrs={"epub:type": "toc"}):
                        continue
                nav_item = item
                nav_type = "html"
                break

    return nav_item, nav_type


def build_epub_spine_docs(book, *, warn_missing: bool = False) -> List[str]:
    docs: List[str] = []
    for spine_entry in book.spine:
        item_id = spine_entry[0]
        item = book.get_item_with_id(item_id)
        if item:
            docs.append(item.get_name())
        elif warn_missing:
            logger.warning("Spine item with id '%s' not found.", item_id)
    return docs


def find_epub_doc_key(
    owner,
    base_href: str,
    doc_order: Dict[str, int],
    doc_order_decoded: Dict[str, int],
) -> Tuple[Optional[str], Optional[int]]:
    for candidate in (base_href, urllib.parse.unquote(base_href)):
        if candidate in doc_order:
            return candidate, doc_order[candidate]
        if candidate in doc_order_decoded:
            return candidate, doc_order_decoded[candidate]

    cache = getattr(owner, "_basename_cache", None)
    if cache is None or cache[0] is not doc_order or cache[1] is not doc_order_decoded:
        by_name: Dict[str, str] = {}
        for key in itertools.chain(doc_order, doc_order_decoded):
            by_name.setdefault(key.split("/")[-1].lower(), key)
        cache = (doc_order, doc_order_decoded, by_name)
        owner._basename_cache = cache
    base_name = urllib.parse.unquote(base_href).split("/")[-1].lower()
    key = cache[2].get(base_name)
    if key is not None:
        if key in doc_order:
            return key, doc_order[key]
        return key, doc_order_decoded[key]
    return None, None


def find_epub_position(
    doc_content: Dict[str, str], doc_href: str, fragment_id: Optional[str]
) -> int:
    if doc_href not in doc_content:
        logger.warning("Document '%s' not found in cached EPUB content.", doc_href)
        return 0
    html_content = doc_content[doc_href]
    if not fragment_id:
        return 0

    try:
        temp_soup = BeautifulSoup(f"<div>{html_content}</div>", "html.parser")
        target_element = temp_soup.find(id=fragment_id)
        if target_element:
            tag_str = str(target_element)
            pos = html_content.find(tag_str[: min(len(tag_str), 200)])
            if pos != -1:
                return pos
    except Exception:
        logger.debug(
            "BeautifulSoup failed to locate id '%s' in %s", fragment_id, doc_href
        )

    safe_fragment_id = re.escape(fragment_id)
    id_name_pattern = re.compile(
        f"<[^>]+(?:id|name)\\s*=\\s*[\"']{safe_fragment_id}[\"']",
        re.IGNORECASE,
    )
    match = id_name_pattern.search(html_content)
    if match:
        return match.start()

    id_pos = html_content.find(f'id="{fragment_id}"')
    name_pos = html_content.find(f'name="{fragment_id}"')
    candidates = [pos for pos in (id_pos, name_pos) if pos != -1]
    if candidates:
        pos = min(candidates)
        tag_start = html_content.rfind("<", 0, pos)
        return tag_start if tag_start != -1 else pos

    logger.warning(
        "Anchor '%s' not found in %s. Defaulting to start.", fragment_id, doc_href
    )
    return 0


def _collect_epub_nav_targets(nav_soup: BeautifulSoup, nav_type: str) -> List[str]:
    targets: List[str] = []
    if nav_type == "ncx":
        for content_node in nav_soup.find_all("content"):
            src = content_node.get("src")
            if src:
                targets.append(str(src).split("#", 1)[0])
    else:
        for link in nav_soup.find_all("a"):
            href = link.get("href")
            if href:
                targets.append(str(href).split("#", 1)[0])
    return targets


def cache_epub_navigation_documents(
    book,
    doc_order: Dict[str, int],
    doc_order_decoded: Dict[str, int],
    nav_soup: BeautifulSoup,
    nav_type: str,
) -> Dict[str, str]:
    needed = set(doc_order) | set(doc_order_decoded)
    for target in _collect_epub_nav_targets(nav_soup, nav_type):
        needed.add(target)
        needed.add(urllib.parse.unquote(target))

    doc_content: Dict[str, str] = {}
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        href = item.get_name()
        href_decoded = urllib.parse.unquote(href)
        if href not in needed and href_decoded not in needed:
            continue
        try:
            html_content = item.get_content().decode("utf-8", errors="ignore")
        except Exception as exc:
            logger.error("Error decoding EPUB document %s: %s", href, exc)
            html_content = ""
        doc_content[href] = html_content
    return doc_content


def _extract_epub_nav_li_title(
    li_element, link_element, span_element, *, modern: bool
) -> str:
    if modern:
        title = "Untitled Section"
        if link_element and link_element.has_attr("href"):
            title = link_element.get_text(strip=True) or title
        elif span_element:
            title = span_element.get_text(strip=True) or title
        else:
            text = "".join(t for t in li_element.stripped_strings)
            if text:
                title = text
        return title.strip() or "Untitled Section"

    title = "Untitled Section"
    if link_element:
        title = link_element.get_text(strip=True) or title
    elif span_element:
        title = span_element.get_text(strip=True) or title

    if not title.strip() or title == "Untitled Section":
        li_text = "".join(
            t for t in li_element.contents if isinstance(t, NavigableString)
        ).strip()
        if li_text:
            title = li_text

    if (not title.strip() or title == "Untitled Section") and span_element:
        title = span_element.get_text(strip=True) or title

    return title


def parse_epub_navigation(
    nav_soup: BeautifulSoup,
    nav_type: str,
    owner,
    doc_order: Dict[str, int],
    doc_order_decoded: Dict[str, int],
    doc_content: Dict[str, str],
    *,
    modern_html_titles: bool = False,
) -> Tuple[List[NavEntry], List[dict]]:
    ordered_entries: List[NavEntry] = []
    nav_tree: List[dict] = []

    if nav_type == "ncx":
        nav_map = nav_soup.find("navMap")
        if not nav_map:
            raise ValueError("NCX navigation missing <navMap>")

        def parse_ncx(nav_point, parent_tree: List[dict]) -> None:
            nav_label = nav_point.find("navLabel")
            content = nav_point.find("content")
            title = (
                nav_label.find("text").get_text(strip=True)
                if nav_label and nav_label.find("text")
                else "Untitled Section"
            )
            src = (
                content.get("src")
                if content and content.has_attr("src")
                else None
            )
            node = {"title": title, "src": src, "children": []}
            has_content = False
            if src:
                base_href, fragment = (
                    src.split("#", 1) if "#" in src else (src, None)
                )
                doc_key, doc_idx = find_epub_doc_key(
                    owner, base_href, doc_order, doc_order_decoded
                )
                if doc_key is not None and doc_idx is not None:
                    position = find_epub_position(doc_content, doc_key, fragment)
                    ordered_entries.append(
                        NavEntry(
                            src=src,
                            title=title,
                            doc_href=doc_key,
                            position=position,
                            doc_order=doc_idx,
                        )
                    )
                    has_content = True
                else:
                    logger.warning(
                        "Navigation entry '%s' points to '%s', which is not in the spine.",
                        title,
                        base_href,
                    )
            node["has_content"] = has_content
            for child_navpoint in nav_point.find_all("navPoint", recursive=False):
                parse_ncx(child_navpoint, node["children"])
            if title and (has_content or node["children"]):
                parent_tree.append(node)

        for nav_point in nav_map.find_all("navPoint", recursive=False):
            parse_ncx(nav_point, nav_tree)
        return ordered_entries, nav_tree

    toc_nav = nav_soup.find("nav", attrs={"epub:type": "toc"})
    if toc_nav is None:
        for nav in nav_soup.find_all("nav"):
            if nav.find("ol"):
                toc_nav = nav
                break
    if toc_nav is None:
        raise ValueError("NAV HTML missing TOC structure")
    top_ol = toc_nav.find("ol", recursive=False)
    if top_ol is None:
        raise ValueError("TOC navigation missing <ol>")

    def parse_li(li_element, parent_tree: List[dict]) -> None:
        link = li_element.find("a", recursive=False)
        span_element = li_element.find("span", recursive=False)
        src = link["href"] if link and "href" in link.attrs else None
        title = _extract_epub_nav_li_title(
            li_element, link, span_element, modern=modern_html_titles
        )
        node = {"title": title, "src": src, "children": []}
        has_content = False
        if src:
            base_href, fragment = (
                src.split("#", 1) if "#" in src else (src, None)
            )
            doc_key, doc_idx = find_epub_doc_key(
                owner, base_href, doc_order, doc_order_decoded
            )
            if doc_key is not None and doc_idx is not None:
                position = find_epub_position(doc_content, doc_key, fragment)
                ordered_entries.append(
                    NavEntry(
                        src=src,
                        title=title,
                        doc_href=doc_key,
                        position=position,
                        doc_order=doc_idx,
                    )
                )
                has_content = True
            else:
                logger.warning(
                    "Navigation entry '%s' points to '%s', which is not in the spine.",
                    title,
                    base_href,
                )
        node["has_content"] = has_content
        for child_ol in li_element.find_all("ol", recursive=False):
            for child_li in child_ol.find_all("li", recursive=False):
                parse_li(child_li, node["children"])
        parent_tree.append(node)

    for li in top_ol.find_all("li", recursive=False):
        parse_li(li, nav_tree)
    return ordered_entries, nav_tree


def _epub_docs_between(
    spine_docs: List[str],
    spine_index: Callable[[str], int],
    current_doc: str,
    next_doc: Optional[str],
) -> List[str]:
    docs: List[str] = []
    try:
        current_idx = spine_index(current_doc)
    except (ValueError, KeyError):
        return docs

    if next_doc is None:
        docs.extend(spine_docs[current_idx + 1 :])
        return docs

    try:
        next_idx = spine_index(next_doc)
    except (ValueError, KeyError):
        return docs

    if current_idx < next_idx:
        docs.extend(spine_docs[current_idx + 1 : next_idx])
    elif current_idx > next_idx:
        docs.extend(spine_docs[current_idx + 1 :])
        docs.extend(spine_docs[:next_idx])
    return docs


def slice_epub_entries(
    ordered_entries: List[NavEntry],
    doc_content: Dict[str, str],
    spine_docs: List[str],
    spine_index: Callable[[str], int],
    *,
    skip_empty_current: bool = True,
) -> List[Tuple[NavEntry, str]]:
    slices: List[Tuple[NavEntry, str]] = []
    num_entries = len(ordered_entries)
    for index, entry in enumerate(ordered_entries):
        next_entry = (
            ordered_entries[index + 1] if index + 1 < num_entries else None
        )
        current_doc = entry.doc_href
        current_pos = entry.position
        current_html = doc_content.get(current_doc, "")
        if skip_empty_current and not current_html:
            slices.append((entry, ""))
            continue

        if next_entry and next_entry.doc_href == current_doc:
            slice_html = current_html[current_pos : next_entry.position]
        else:
            slice_html = current_html[current_pos:]
            if next_entry:
                for doc_href in _epub_docs_between(
                    spine_docs, spine_index, current_doc, next_entry.doc_href
                ):
                    slice_html += doc_content.get(doc_href, "")
                slice_html += doc_content.get(next_entry.doc_href, "")[
                    : next_entry.position
                ]
            else:
                for doc_href in _epub_docs_between(
                    spine_docs, spine_index, current_doc, None
                ):
                    slice_html += doc_content.get(doc_href, "")

        if not slice_html.strip():
            if current_html:
                logger.warning(
                    "No content found for navigation source '%s'. Using full document fallback.",
                    entry.src,
                )
                slice_html = current_html
            else:
                slice_html = ""
        slices.append((entry, slice_html))
    return slices


def extract_epub_navigation(
    book,
    nav_item,
    nav_type: str,
    owner,
    *,
    modern_html_titles: bool,
    skip_empty_current: bool,
) -> EpubNavigationData:
    parser_type = "html.parser" if nav_type == "html" else "xml"
    try:
        nav_content = nav_item.get_content().decode("utf-8", errors="ignore")
        nav_soup = BeautifulSoup(nav_content, parser_type)
    except Exception as exc:
        raise ValueError(f"Failed to parse navigation content: {exc}")

    spine_docs = build_epub_spine_docs(book)
    doc_order = {href: index for index, href in enumerate(spine_docs)}
    spine_pos: Dict[str, int] = {}
    for index, href in enumerate(spine_docs):
        spine_pos.setdefault(href, index)
    doc_order_decoded = {
        urllib.parse.unquote(href): index for href, index in doc_order.items()
    }
    doc_content = cache_epub_navigation_documents(
        book, doc_order, doc_order_decoded, nav_soup, nav_type
    )
    ordered_entries, nav_tree = parse_epub_navigation(
        nav_soup,
        nav_type,
        owner,
        doc_order,
        doc_order_decoded,
        doc_content,
        modern_html_titles=modern_html_titles,
    )
    ordered_entries.sort(key=lambda entry: (entry.doc_order, entry.position))
    slices = slice_epub_entries(
        ordered_entries,
        doc_content,
        spine_docs,
        lambda href: spine_pos[href],
        skip_empty_current=skip_empty_current,
    )
    return EpubNavigationData(
        spine_docs=spine_docs,
        spine_pos=spine_pos,
        doc_order=doc_order,
        doc_order_decoded=doc_order_decoded,
        doc_content=doc_content,
        ordered_entries=ordered_entries,
        nav_tree=nav_tree,
        slices=slices,
    )


def build_epub_prefix_html(
    spine_docs: List[str],
    doc_content: Dict[str, str],
    first_entry: NavEntry,
    start_index: int,
) -> str:
    prefix_html = ""
    for doc_idx in range(start_index):
        if 0 <= doc_idx < len(spine_docs):
            prefix_html += doc_content.get(spine_docs[doc_idx], "")
    prefix_html += doc_content.get(first_entry.doc_href, "")[
        : first_entry.position
    ]
    return prefix_html


def extract_epub_spine_documents(
    book,
    spine_docs: List[str],
    *,
    cleaner: Callable[[str], str] = clean_text,
    process_lists: bool = True,
    safe_list_start: bool = True,
) -> Tuple[Dict[str, str], List[EpubSpineText]]:
    spine_set = set(spine_docs)
    doc_content: Dict[str, str] = {}
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        href = item.get_name()
        if href not in spine_set:
            continue
        try:
            html_content = item.get_content().decode("utf-8", errors="ignore")
        except Exception as exc:
            logger.error("Error decoding EPUB document %s: %s", href, exc)
            html_content = ""
        doc_content[href] = html_content

    docs: List[EpubSpineText] = []
    for index, doc_href in enumerate(spine_docs):
        html_content = doc_content.get(doc_href, "")
        if not html_content:
            continue
        text = epub_html_to_text(
            html_content,
            cleaner=cleaner,
            process_lists=process_lists,
            safe_list_start=safe_list_start,
        )
        docs.append(
            EpubSpineText(
                index=index, href=doc_href, html=html_content, text=text
            )
        )
    return doc_content, docs


def epub_html_to_text(
    html: str,
    *,
    cleaner: Callable[[str], str] = clean_text,
    process_lists: bool = True,
    safe_list_start: bool = True,
) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")

    # Ensure block boundaries survive soup.get_text(): without explicit
    # markers, tags like <br>/<section>/<td> concatenate with ZERO
    # characters (e.g. 'it."Test'), breaking TXT output and subtitles.
    prepare_soup_block_breaks(soup)

    if process_lists:
        for ol in soup.find_all("ol"):
            start_attr = ol.get("start")
            if safe_list_start:
                try:
                    start = int(str(start_attr)) if start_attr is not None else 1
                except (TypeError, ValueError):
                    start = 1
            else:
                start = int(ol.get("start", 1))
            for idx, li in enumerate(ol.find_all("li", recursive=False)):
                number_text = f"{start + idx}) "
                existing = li.string
                if isinstance(existing, NavigableString):
                    existing.replace_with(NavigableString(number_text + str(existing)))
                else:
                    li.insert(0, NavigableString(number_text))
    for tag in soup.find_all(["sup", "sub"]):
        tag.decompose()
    text = cleaner(soup.get_text())
    return text.strip()


def _extract_epub(path: Path) -> ExtractionResult:
    extractor = EpubExtractor(path)
    return extractor.extract()


class EpubExtractor:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.book = load_epub_book(path, recover_missing=False)
        self.doc_content: Dict[str, str] = {}
        self.spine_docs: List[str] = []
        self._spine_pos: Dict[str, int] = {}
        self._spine_pos_src: Optional[List[str]] = None

    def _spine_index(self, href: str) -> int:
        # First-occurrence index, equivalent to list.index() but O(1).
        if self._spine_pos_src is not self.spine_docs:
            pos: Dict[str, int] = {}
            for i, doc in enumerate(self.spine_docs):
                pos.setdefault(doc, i)
            self._spine_pos = pos
            self._spine_pos_src = self.spine_docs
        try:
            return self._spine_pos[href]
        except KeyError:
            raise ValueError(href) from None

    def extract(self) -> ExtractionResult:
        metadata_source = self._collect_metadata()
        try:
            chapters = self._process_nav()
        except Exception as exc:
            logger.warning(
                "EPUB navigation processing failed for %s: %s. Falling back to spine order.",
                self.path.name,
                exc,
                exc_info=True,
            )
            chapters = self._process_spine_fallback()
        if not chapters:
            chapters = [ExtractedChapter(title=self.path.stem, text="")]
        metadata = _build_metadata_payload(
            metadata_source, len(chapters), "epub", self.path.stem
        )
        metadata.setdefault("chapter_count", str(len(chapters)))
        if metadata_source.series:
            series_text = str(metadata_source.series).strip()
            if series_text:
                metadata.setdefault("series", series_text)
                metadata.setdefault("series_name", series_text)
                metadata.setdefault("seriesname", series_text)
        if metadata_source.series_index:
            idx_text = str(metadata_source.series_index).strip()
            if idx_text:
                metadata.setdefault("series_index", idx_text)
                metadata.setdefault("series_sequence", idx_text)
                metadata.setdefault("book_number", idx_text)
        cover_image, cover_mime = self._extract_cover()
        return ExtractionResult(
            chapters=chapters,
            metadata=metadata,
            cover_image=cover_image,
            cover_mime=cover_mime,
        )

    def _collect_metadata(self) -> MetadataSource:
        return collect_epub_metadata(self.book)

    def _extract_cover(self) -> Tuple[Optional[bytes], Optional[str]]:
        try:
            for item in self.book.get_items_of_type(ebooklib.ITEM_COVER):
                data = item.get_content()
                if data:
                    media_type = getattr(item, "media_type", None)
                    return data, media_type
        except Exception as exc:
            logger.debug("Failed to read dedicated EPUB cover image: %s", exc)

        try:
            for item in self.book.get_items_of_type(ebooklib.ITEM_IMAGE):
                name = item.get_name().lower()
                if "cover" not in name and "front" not in name:
                    continue
                data = item.get_content()
                if not data:
                    continue
                media_type = getattr(item, "media_type", None)
                if not media_type:
                    media_type = mimetypes.guess_type(name)[0]
                return data, media_type
        except Exception as exc:
            logger.debug("Failed to locate fallback EPUB cover image: %s", exc)

        return None, None

    def _process_nav(self) -> List[ExtractedChapter]:
        nav_item, nav_type = self._find_navigation_item()
        if not nav_item or not nav_type:
            raise ValueError("No navigation document found")

        data = extract_epub_navigation(
            self.book,
            nav_item,
            nav_type,
            self,
            modern_html_titles=True,
            skip_empty_current=True,
        )
        self.spine_docs = data.spine_docs
        self.doc_content = data.doc_content
        if not data.ordered_entries:
            raise ValueError("No navigation entries found")

        chapters: List[ExtractedChapter] = []
        for entry, slice_html in data.slices:
            text = self._html_to_text(slice_html)
            if not text:
                continue
            title = entry.title or "Untitled Section"
            chapters.append(ExtractedChapter(title=title, text=text))
        self._append_prefix_content(data.ordered_entries, chapters)
        return chapters

    def _process_spine_fallback(self) -> List[ExtractedChapter]:
        self.spine_docs = self._build_spine_docs()
        doc_content, docs = extract_epub_spine_documents(
            self.book, self.spine_docs, cleaner=clean_text
        )
        self.doc_content = doc_content
        chapters: List[ExtractedChapter] = []
        for doc in docs:
            if not doc.text:
                continue
            title = self._resolve_document_title(
                doc.html, fallback=f"Untitled Chapter {doc.index + 1}"
            )
            chapters.append(ExtractedChapter(title=title, text=doc.text))
        return chapters

    def _find_navigation_item(self) -> Tuple[Optional[epub.EpubItem], Optional[str]]:
        return find_epub_nav_item(
            self.book,
            include_nav_properties=False,
            validate_heuristic_nav=True,
        )

    def _build_spine_docs(self) -> List[str]:
        return build_epub_spine_docs(self.book)

    def _find_doc_key(
        self,
        base_href: str,
        doc_order: Dict[str, int],
        doc_order_decoded: Dict[str, int],
    ) -> Tuple[Optional[str], Optional[int]]:
        return find_epub_doc_key(
            self, base_href, doc_order, doc_order_decoded
        )

    def _find_position_robust(self, doc_href: str, fragment_id: Optional[str]) -> int:
        return find_epub_position(self.doc_content, doc_href, fragment_id)

    def _slice_entries(self, ordered_entries: List[NavEntry]) -> List[ExtractedChapter]:
        slices = slice_epub_entries(
            ordered_entries,
            self.doc_content,
            self.spine_docs,
            self._spine_index,
            skip_empty_current=True,
        )
        chapters: List[ExtractedChapter] = []
        for entry, slice_html in slices:
            text = self._html_to_text(slice_html)
            if not text:
                continue
            title = entry.title or "Untitled Section"
            chapters.append(ExtractedChapter(title=title, text=text))
        return chapters

    def _append_prefix_content(
        self,
        ordered_entries: List[NavEntry],
        chapters: List[ExtractedChapter],
    ) -> None:
        if not ordered_entries:
            return
        first_entry = ordered_entries[0]
        if first_entry.position <= 0:
            return
        try:
            first_idx = self._spine_index(first_entry.doc_href)
        except ValueError:
            first_idx = -1
        prefix_html = build_epub_prefix_html(
            self.spine_docs,
            self.doc_content,
            first_entry,
            first_idx if first_idx > 0 else 0,
        )
        prefix_text = self._html_to_text(prefix_html)
        if prefix_text and (not chapters or prefix_text != chapters[0].text):
            chapters.insert(
                0, ExtractedChapter(title="Introduction", text=prefix_text)
            )

    def _html_to_text(self, html: str) -> str:
        return epub_html_to_text(html, cleaner=clean_text)

    def _resolve_document_title(self, html_content: str, fallback: str) -> str:
        soup = BeautifulSoup(html_content, "html.parser")
        if soup.title and soup.title.string:
            return soup.title.string.strip()
        for heading_tag in ("h1", "h2", "h3"):
            heading = soup.find(heading_tag)
            if heading and heading.get_text(strip=True):
                return heading.get_text(strip=True)
        return fallback
