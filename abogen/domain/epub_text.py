"""Helpers for the reading text of an EPUB content document."""

from copy import copy
from xml.dom import minidom
from xml.parsers.expat import ExpatError

from ebooklib.epub import EpubItem

from abogen.domain.settings_core import coerce_bool
from abogen.utils import load_config

_EPUB_NAMESPACE = "http://www.idpf.org/2007/ops"
_XHTML_NAMESPACE = "http://www.w3.org/1999/xhtml"


def skip_footnotes_for_import() -> bool:
    """Read the shared, opt-in EPUB import preference."""
    return coerce_bool(load_config().get("skip_epub_footnotes"), False)


def _empty_marked_footnotes(content: str | bytes) -> str | bytes:
    try:
        document = minidom.parseString(content)
    except ExpatError:
        # Leave malformed XHTML to the existing best-effort HTML reader.
        return content

    changed = False
    with document:
        for node in document.getElementsByTagNameNS(_XHTML_NAMESPACE, "*"):
            if node.ownerDocument is None:
                continue  # A containing footnote already removed this node.
            if "footnote" not in node.getAttributeNS(_EPUB_NAMESPACE, "type").split():
                continue
            # Retain the wrapper, its anchor ID and paragraph boundaries.
            for child in list(node.childNodes):
                node.removeChild(child).unlink()
                changed = True
        if changed:
            return document.toxml(encoding="utf-8")
    return content


def read_chapter_html(item: EpubItem, *, skip_footnotes: bool = False) -> str:
    """Read chapter HTML, optionally omitting explicitly marked EPUB footnotes."""
    if skip_footnotes and isinstance(item.content, (str, bytes)):
        # EbookLib may rebuild <html> and discard source namespace declarations.
        # Resolve epub:type against the original XHTML, before converting it.
        content = item.content
        filtered = _empty_marked_footnotes(content)
        if filtered is not content:
            item = copy(item)
            item.set_content(filtered)
    return item.get_content().decode("utf-8", errors="ignore")
