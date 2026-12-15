import logging
import os
from abc import ABC, abstractmethod

import fitz  # PyMuPDF

from abogen.utils import detect_encoding
from abogen.domain.subtitle_utils import clean_text as legacy_clean_text
from abogen.domain.text_utils import calculate_text_length
from abogen.domain.text_extractor import (
    build_epub_prefix_html,
    build_epub_spine_docs,
    build_pdf_navigation,
    collect_epub_metadata,
    epub_html_to_text,
    extract_epub_navigation,
    extract_epub_spine_documents,
    extract_pdf_document,
    find_epub_doc_key,
    find_epub_nav_item,
    find_epub_position,
    load_epub_book,
    markdown_toc_to_nav,
    parse_markdown_document,
    pdf_page_title,
)


class BaseBookParser(ABC):
    """
    Abstract base class for parsing different book formats.
    """

    def __init__(self, book_path):
        self.book_path = os.path.normpath(os.path.abspath(book_path))
        self.content_texts = {}
        self.content_lengths = {}
        self.book_metadata = {}
        # Unified structure for navigation: list of dicts
        # { 'title': str, 'src': str, 'children': [], 'has_content': bool }
        self.processed_nav_structure = []
        self.load()

    @abstractmethod
    def load(self):
        """Load the book file."""
        pass

    def close(self):
        """Close any open file handles."""
        pass

    def __enter__(self):
        # Already loaded in __init__, or lazily.
        # Just ensure we have resources if needed, or do nothing.
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @abstractmethod
    def process_content(self, replace_single_newlines=True):
        """Process the book content to extract text and structure."""
        pass

    @property
    @abstractmethod
    def file_type(self):
        """Return the type of the file (pdf, epub, markdown)."""
        pass

    def get_chapters(self):
        """Return a list of chapter IDs and Names."""
        chapters = []
        if self.processed_nav_structure:

            def flatten_nav(nodes):
                for node in nodes:
                    if node.get("has_content"):
                        chapters.append((node["src"], node["title"]))
                    if node.get("children"):
                        flatten_nav(node["children"])

            flatten_nav(self.processed_nav_structure)
        else:
            # Fallback for simple content without nav structure
            for ch_id, content in self.content_texts.items():
                # This could be improved, but serves as a generic fallback
                chapters.append((ch_id, ch_id))
        return chapters

    def get_formatted_text(self):
        """
        Returns the full text of the book formatted with chapter markers.
        """
        chapters = self.get_chapters()
        full_text = []

        for chapter_id, chapter_name in chapters:
            text = self.content_texts.get(chapter_id, "")
            if text:
                full_text.append(f"\n<<CHAPTER_MARKER:{chapter_name}>>\n")
                full_text.append(text)

        return "\n".join(full_text)

    def get_metadata(self):
        """Return extracted metadata."""
        return self.book_metadata


class PdfParser(BaseBookParser):
    def __init__(self, book_path):
        self.pdf_doc = None
        super().__init__(book_path)

    @property
    def file_type(self):
        return "pdf"

    def load(self):
        try:
            self.pdf_doc = fitz.open(self.book_path)
        except Exception as e:
            logging.error(f"Error loading PDF {self.book_path}: {e}")
            raise

    def close(self):
        if self.pdf_doc:
            self.pdf_doc.close()
            self.pdf_doc = None

    def _extract_book_metadata(self):
        # PDF metadata extraction is handled by text_extractor for core flows.
        pass

    def process_content(self, replace_single_newlines=True):
        if not self.pdf_doc:
            self.load()

        data = extract_pdf_document(
            self.pdf_doc,
            cleaner=legacy_clean_text,
            strip_pages=False,
        )
        page_texts = []
        for page in data.pages:
            page_id = f"page_{page.number}"
            self.content_texts[page_id] = page.text
            self.content_lengths[page_id] = calculate_text_length(page.text)
            page_texts.append(page.text)

        if not data.toc:
            self.processed_nav_structure = build_pdf_navigation(page_texts, [])
        else:
            self.processed_nav_structure = self._build_structure_from_toc(data.toc)

        return self.content_texts, self.content_lengths

    def _get_page_title(self, page_num, text):
        return pdf_page_title(page_num, text)

    def _build_structure_from_toc(self, toc):
        page_count = len(self.pdf_doc) if self.pdf_doc else 0
        page_texts = [
            self.content_texts.get(f"page_{page_index + 1}", "")
            for page_index in range(page_count)
        ]
        return build_pdf_navigation(page_texts, toc)


class MarkdownParser(BaseBookParser):
    def __init__(self, book_path):
        self.markdown_text = None
        super().__init__(book_path)

    @property
    def file_type(self):
        return "markdown"

    def load(self):
        try:
            encoding = detect_encoding(self.book_path)
            with open(self.book_path, "r", encoding=encoding, errors="replace") as f:
                self.markdown_text = f.read()
        except Exception as e:
            logging.error(f"Error reading markdown file: {e}")
            self.markdown_text = ""

    def process_content(self, replace_single_newlines=True):
        if self.markdown_text is None:
            self.load()

        self._process_markdown_content()
        return self.content_texts, self.content_lengths

    def _convert_markdown_toc_to_nav(self, toc_tokens):
        return markdown_toc_to_nav(toc_tokens)

    def _process_markdown_content(self):
        if not self.markdown_text:
            return

        document = parse_markdown_document(
            self.markdown_text,
            os.path.splitext(os.path.basename(self.book_path))[0],
            cleaner=legacy_clean_text,
            strip_frontmatter=False,
        )
        self.processed_nav_structure = document.nav_tree

        cleaned_full_text = legacy_clean_text(document.text)

        # If no TOC found, treat as single chapter
        if not self.processed_nav_structure:
            chapter_id = "markdown_content"
            self.content_texts[chapter_id] = cleaned_full_text
            self.content_lengths[chapter_id] = calculate_text_length(
                cleaned_full_text
            )
            return

        for section in document.sections:
            chapter_id = section.header_id
            if section.text:
                full_content = f"{section.title}\n\n{section.text}"
                self.content_texts[chapter_id] = full_content
                self.content_lengths[chapter_id] = calculate_text_length(
                    full_content
                )
            else:
                self.content_texts[chapter_id] = section.title
                self.content_lengths[chapter_id] = calculate_text_length(
                    section.title
                )

    def get_chapters(self):
        chapters = super().get_chapters()
        if not chapters and "markdown_content" in self.content_texts:
            chapters.append(("markdown_content", "Content"))
        return chapters


class EpubParser(BaseBookParser):
    def __init__(self, book_path):
        self.book = None
        self.doc_content = {}
        super().__init__(book_path)

    @property
    def file_type(self):
        return "epub"

    def load(self):
        self.book = load_epub_book(self.book_path, recover_missing=True)

    def process_content(self, replace_single_newlines=True):
        if not self.book:
            self.load()

        self.book_metadata = self._extract_book_metadata()
        try:
            nav_item, nav_type = self._identify_nav_item()
            self._execute_nav_parsing_logic(nav_item, nav_type)
        except Exception as e:
            logging.warning(f"EPUB nav processing failed: {e}. Falling back to spine.")
            self._process_epub_content_spine_fallback()

        return self.content_texts, self.content_lengths

    def _extract_book_metadata(self):
        metadata = {}
        if not self.book:
            return metadata

        source = collect_epub_metadata(self.book)
        metadata["title"] = (
            source.title
            if source.title is not None
            else os.path.splitext(os.path.basename(self.book_path))[0]
        )
        metadata["author"] = (
            source.authors[0] if source.authors else "Unknown Author"
        )
        metadata["language"] = (
            source.language if source.language is not None else "en"
        )
        return metadata

    def _find_doc_key(self, base_href, doc_order, doc_order_decoded):
        return find_epub_doc_key(
            self, base_href, doc_order, doc_order_decoded
        )

    def _find_position_robust(self, doc_href, fragment_id):
        return find_epub_position(self.doc_content, doc_href, fragment_id)

    def _identify_nav_item(self):
        return find_epub_nav_item(
            self.book,
            include_nav_properties=True,
            validate_heuristic_nav=False,
        )

    def _execute_nav_parsing_logic(self, nav_item, nav_type):
        data = extract_epub_navigation(
            self.book,
            nav_item,
            nav_type,
            self,
            modern_html_titles=False,
            skip_empty_current=False,
        )
        self.content_texts = {}
        self.content_lengths = {}
        self.doc_content = data.doc_content
        self.processed_nav_structure = data.nav_tree
        if not data.ordered_entries:
            raise ValueError("No valid navigation entries found after parsing")

        for entry, slice_html in data.slices:
            if slice_html.strip():
                text = epub_html_to_text(
                    slice_html,
                    cleaner=legacy_clean_text,
                    process_lists=True,
                    safe_list_start=False,
                )
                if text:
                    self.content_texts[entry.src] = text
                    self.content_lengths[entry.src] = calculate_text_length(text)
                else:
                    self.content_texts[entry.src] = ""
                    self.content_lengths[entry.src] = 0
            else:
                self.content_texts[entry.src] = ""
                self.content_lengths[entry.src] = 0

        if data.ordered_entries:
            first_entry = data.ordered_entries[0]
            prefix_html = build_epub_prefix_html(
                data.spine_docs,
                self.doc_content,
                first_entry,
                first_entry.doc_order,
            )
            if prefix_html.strip():
                prefix_text = epub_html_to_text(
                    prefix_html,
                    cleaner=legacy_clean_text,
                    process_lists=False,
                    safe_list_start=False,
                )
                if prefix_text:
                    prefix_chapter_src = "internal:prefix_content"
                    self.content_texts[prefix_chapter_src] = prefix_text
                    self.content_lengths[prefix_chapter_src] = len(prefix_text)
                    self.processed_nav_structure.insert(
                        0,
                        {
                            "src": prefix_chapter_src,
                            "title": "Introduction",
                            "children": [],
                            "has_content": True,
                        },
                    )

    def _process_epub_content_spine_fallback(self):
        """
        Process EPUB content using the spine (linear reading order)
        when navigation processing fails.
        """
        logging.info("Using spine fallback for EPUB processing.")
        spine_docs = build_epub_spine_docs(self.book, warn_missing=True)
        doc_content, docs = extract_epub_spine_documents(
            self.book,
            spine_docs,
            cleaner=legacy_clean_text,
            process_lists=True,
            safe_list_start=False,
        )
        self.doc_content = doc_content
        self.content_texts = {}
        self.content_lengths = {}
        for doc in docs:
            if doc.text:
                self.content_texts[doc.href] = doc.text
                self.content_lengths[doc.href] = calculate_text_length(
                    doc.text
                )

    def get_chapters(self):
        chapters = super().get_chapters()
        if not chapters:
            # Use spine order fallback if no Nav structure
            if self.book:
                for href in build_epub_spine_docs(self.book):
                    if href in self.content_texts:
                        chapters.append((href, href))
        return chapters


def get_book_parser(book_path, file_type=None):
    """
    Factory function to get the appropriate parser instance.
    """
    book_path = os.path.normpath(os.path.abspath(book_path))

    if not file_type:
        if book_path.lower().endswith(".pdf"):
            file_type = "pdf"
        elif book_path.lower().endswith((".md", ".markdown")):
            file_type = "markdown"
        else:
            file_type = "epub"

    if file_type == "pdf":
        return PdfParser(book_path)
    elif file_type == "markdown":
        return MarkdownParser(book_path)
    elif file_type == "epub":
        return EpubParser(book_path)
    else:
        raise ValueError(f"Unsupported file type: {file_type}")
