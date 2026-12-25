"""Extract text-based PDF legal documents into Markdown-ish plain text.

pdfplumber (pdfminer-based, MIT-licensed) reads the text layer directly;
scanned image-only PDFs produce no text and are reported distinctly so the
caller can skip them without failing the whole document.
"""

from __future__ import annotations

import re
from io import BytesIO

import pdfplumber


class PdfNoTextLayerError(ValueError):
    """Raised when a PDF contains no extractable text (scanned image document)."""


# Headings are recognized by the legal Markdown parser only when wrapped in
# bold markers and separated from the following body by a blank line — the
# layout HTML and DOCX conversions produce naturally. PDF text extraction has
# no styling, so heading-looking lines are synthesized here.
_PDF_ARTICLE_HEADING = re.compile(r"^Điều\s+\d+[a-zA-Z]?(?:\s*[.:–—-]|\s)\s*\S.*$", re.IGNORECASE)
_PDF_SECTION_HEADING = re.compile(
    r"^(?:Chương|Phần|Mục|Tiểu mục)\s+(?:[IVXLCDM]+|\d+(?:\.\d+)*)(?:\s*[.:–—-]|\s)\s*\S.*$",
    re.IGNORECASE,
)


def convert_pdf_to_markdown(content: bytes) -> str:
    """Convert a text-based PDF into Markdown plain text, preserving page order."""
    if not content:
        raise ValueError("VBPL PDF attachment is empty")
    try:
        with pdfplumber.open(BytesIO(content)) as pdf:
            page_texts = [_page_markdown(page) for page in pdf.pages]
    except Exception as error:
        raise ValueError("VBPL PDF attachment is invalid or unreadable") from error
    markdown = "\n\n".join(_isolate_headings(text) for text in page_texts if text.strip())
    markdown = re.sub(r"\n{3,}", "\n\n", markdown.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not markdown:
        raise PdfNoTextLayerError("VBPL PDF attachment has no extractable text layer")
    return f"{markdown}\n"


def markdown_from_plain_text(text: str) -> str:
    """Turn tool-extracted plain text (e.g. OCR sidecars) into legal Markdown."""
    pages = [page for page in re.split(r"\f", text) if page.strip()]
    if not pages:
        pages = [text]
    markdown = "\n\n".join(_isolate_headings(page) for page in pages)
    markdown = re.sub(r"\n{3,}", "\n\n", markdown.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not markdown:
        raise PdfNoTextLayerError("Extracted plain text is empty")
    return f"{markdown}\n"


def _isolate_headings(text: str) -> str:
    """Wrap heading-like lines in bold markers and give them their own paragraph."""
    lines: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        bare = stripped.strip("*_ ").strip()
        if bare and (_PDF_ARTICLE_HEADING.match(bare) or _PDF_SECTION_HEADING.match(bare)):
            lines.extend(["", f"**{bare}**", ""])
        else:
            lines.append(line)
    return "\n".join(lines)


def _page_markdown(page: pdfplumber.page.Page) -> str:
    """Extract a page's text lines; pdfplumber groups them in reading order."""
    text = page.extract_text()
    if not text:
        return ""
    # Some VBPL PDF fonts map ASCII punctuation to look-alike code points
    # (Greek question mark for ";", soft hyphen for "-"); normalize so
    # downstream citation and heading parsing works.
    text = text.replace("\u037e", ";").replace("\uff1b", ";").replace("\u00ad", "-")
    return re.sub(r"[ \t]+\n", "\n", text).strip()
