from pathlib import Path

import pytest

from src.applications.tillegal.ingestion.crawler.parsers.pdf_to_markdown import (
    PdfNoTextLayerError,
    convert_pdf_to_markdown,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_pdf_text_is_extracted_in_page_order() -> None:
    markdown = convert_pdf_to_markdown((FIXTURES / "vbpl_vietnamese_two_pages.pdf").read_bytes())

    assert "Điều 1. Trách nhiệm của cơ quan nhà nước." in markdown
    assert "Điều 2. Hiệu lực thi hành." in markdown
    assert markdown.index("Điều 1") < markdown.index("Điều 2")
    assert markdown.endswith("\n")


def test_pdf_with_no_text_layer_is_reported_distinctly() -> None:
    # An image-only page (scanned document) has no text layer; downstream code
    # records a skip reason instead of failing the whole document.
    with pytest.raises(PdfNoTextLayerError):
        convert_pdf_to_markdown((FIXTURES / "vbpl_blank_no_text.pdf").read_bytes())


def test_pdf_headings_are_isolated_into_their_own_paragraphs() -> None:
    # PDF lines come with no blank-line structure; heading-looking lines must
    # be wrapped in bold markers and separated from surrounding body so the
    # legal parser treats them as headings instead of merging them into the
    # following paragraph (which would drop article text from retrieval).
    markdown = convert_pdf_to_markdown((FIXTURES / "vbpl_vietnamese_headings.pdf").read_bytes())

    assert "**Điều 1. Phạm vi điều chỉnh**" in markdown
    assert "\n\n**Điều 1. Phạm vi điều chỉnh**\n\n" in markdown
    assert "**Điều 2. Nguyên tắc thực hiện**" in markdown
    # Non-heading lines keep their original single-newline layout.
    assert "Căn cứ Nghị định số 43/2017/NĐ-CP ngày 14 tháng 4 năm 2017;\n" in markdown


def test_pdf_end_to_end_produces_article_and_citation_blocks() -> None:
    # Full pipeline regression for the reported issue: a PDF document must
    # yield one block per preamble citation (never merged into a single blob)
    # and retrieval chunks for article body text under the article breadcrumb.
    import uuid

    from src.applications.tillegal.ingestion.crawler.parsers.html_to_markdown import clean_legal_markdown
    from src.applications.tillegal.ingestion.crawler.parsers.legal_markdown import parse_legal_markdown

    markdown = clean_legal_markdown(convert_pdf_to_markdown((FIXTURES / "vbpl_vietnamese_headings.pdf").read_bytes()))
    parsed = parse_legal_markdown(markdown, source_document_id=uuid.uuid4(), title="Nghị định thử")

    citation_blocks = [block for block in parsed.blocks if block.content.startswith("Căn cứ")]
    assert len(citation_blocks) == 2
    article_chunks = [chunk for chunk in parsed.chunks if "Điều 1" in chunk.metadata["breadcrumb"]]
    assert any("Nghị định này quy định về thông tin" in chunk.content for chunk in article_chunks)


def test_corrupt_pdf_raises_value_error() -> None:
    with pytest.raises(ValueError) as caught:
        convert_pdf_to_markdown(b"%PDF-1.7 broken bytes")
    assert not isinstance(caught.value, PdfNoTextLayerError)


def test_empty_pdf_bytes_raise_value_error() -> None:
    with pytest.raises(ValueError, match="empty"):
        convert_pdf_to_markdown(b"")
