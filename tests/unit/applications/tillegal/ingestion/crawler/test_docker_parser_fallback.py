"""Docker conversion fallbacks for legacy DOC and scanned PDF attachments."""

import pytest

from src.application.services.vbpl_document_ingestion_service import _convert_markdown_source
from src.applications.tillegal.ingestion.crawler.parsers.pdf_to_markdown import (
    PdfNoTextLayerError,
    markdown_from_plain_text,
)
from src.applications.tillegal.ingestion.crawler.parsers.word_to_markdown import (
    LegacyDocConverterUnavailableError,
    convert_doc_text_to_markdown,
)
from src.applications.tillegal.ingestion.crawler.vbpl_document import VbplAttachment
from src.core.config import VbplCrawlSettings

SETTINGS = VbplCrawlSettings(
    docker_parser_enabled=True,
    docker_parser_image="vbpl-parser:test",
    docker_parser_timeout_seconds=30,
)

DOC_ATTACHMENT = VbplAttachment("vanban.doc", "doc/vanban.doc", "application/msword", 10)


def test_ocr_fallback_converts_scanned_pdf(monkeypatch):
    from src.application.services import vbpl_document_ingestion_service as service

    def no_text_layer(content):
        raise PdfNoTextLayerError("no extractable text")

    monkeypatch.setattr(service, "convert_pdf_to_markdown", no_text_layer)
    seen = {}

    def fake_ocr(content, image, timeout):
        seen["image"] = image
        seen["timeout"] = timeout
        return "CHƯƠNG I\n\nQUY ĐỊNH CHUNG\fĐiều 1. Phạm vi\fĐiều 1 có nội dung."

    monkeypatch.setattr(service, "ocr_pdf_via_docker", fake_ocr)

    markdown = service._convert_pdf_with_fallback(b"%PDF-scanned", SETTINGS)

    assert seen == {"image": "vbpl-parser:test", "timeout": 30}
    assert "**Điều 1. Phạm vi**" in markdown


def test_ocr_fallback_respects_disabled_setting(monkeypatch):
    from src.application.services import vbpl_document_ingestion_service as service

    monkeypatch.setattr(
        service,
        "convert_pdf_to_markdown",
        lambda content: (_ for _ in ()).throw(PdfNoTextLayerError("no text")),
    )
    disabled = VbplCrawlSettings()
    with pytest.raises(PdfNoTextLayerError):
        service._convert_pdf_with_fallback(b"%PDF-scanned", disabled)
    with pytest.raises(PdfNoTextLayerError):
        service._convert_pdf_with_fallback(b"%PDF-scanned", None)


def test_doc_fallback_uses_docker_antiword(monkeypatch):
    from src.application.services import vbpl_document_ingestion_service as service

    def unavailable(content, file_name, timeout):
        raise LegacyDocConverterUnavailableError("antiword missing")

    monkeypatch.setattr(service, "convert_word_to_markdown", unavailable)
    monkeypatch.setattr(
        service,
        "convert_doc_via_docker",
        lambda content, image, timeout: "Điều 1. Nội dung văn bản thử nghiệm",
    )
    markdown = _convert_markdown_source(DOC_ATTACHMENT, b"ole-bytes", SETTINGS)
    assert "Điều 1" in markdown


def test_doc_fallback_respects_disabled_setting(monkeypatch):
    from src.application.services import vbpl_document_ingestion_service as service

    monkeypatch.setattr(
        service,
        "convert_word_to_markdown",
        lambda *args, **kwargs: (_ for _ in ()).throw(LegacyDocConverterUnavailableError("antiword missing")),
    )
    with pytest.raises(LegacyDocConverterUnavailableError):
        _convert_markdown_source(DOC_ATTACHMENT, b"ole-bytes", VbplCrawlSettings())


def test_markdown_from_plain_text_isolates_headings_and_pages():
    markdown = markdown_from_plain_text("CHƯƠNG I. QUY ĐỊNH CHUNG\r\nMở đầu\fĐiều 1. Phạm vi\r\nNội dung điều 1.")
    assert "**CHƯƠNG I. QUY ĐỊNH CHUNG**" in markdown
    assert "**Điều 1. Phạm vi**" in markdown
    assert "\r" not in markdown


def test_convert_doc_text_to_markdown_cleans_layout_noise():
    markdown = convert_doc_text_to_markdown("Điều 1.\f\fNội dung.\n\n\n\nĐiều 2. Khác.")
    assert "\f" not in markdown
    assert "\n\n\n" not in markdown
