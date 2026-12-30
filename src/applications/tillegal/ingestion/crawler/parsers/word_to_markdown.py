"""Extract text and basic structure from legacy DOC and DOCX legal documents."""

from __future__ import annotations

import re
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import BinaryIO

_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{_WORD_NS}}}"
_BOLD = f"{_W}b"
_ITALIC = f"{_W}i"


class LegacyDocConverterUnavailableError(RuntimeError):
    """Raised when the worker cannot find antiword for a legacy DOC file."""


def convert_word_to_markdown(content: bytes, file_name: str, timeout_seconds: float = 60) -> str:
    """Convert a DOCX package or legacy DOC file into UTF-8 Markdown."""
    markdown, _ = convert_word_with_source_text(content, file_name, timeout_seconds)
    return markdown


def convert_doc_text_to_markdown(source_text: str) -> str:
    """Normalize already-extracted legacy-DOC text into Markdown."""
    markdown = _normalize_legacy_layout(source_text)
    return _clean_word_markdown(markdown)


def convert_word_with_source_text(content: bytes, file_name: str, timeout_seconds: float = 60) -> tuple[str, str]:
    """Return Markdown and extracted text before removing administrative headers."""
    extension = Path(file_name).suffix.lower()
    if extension == ".docx":
        markdown = source_text = _convert_docx(content)
    elif extension == ".doc":
        source_text = _convert_legacy_doc(content, file_name, timeout_seconds)
        markdown = _normalize_legacy_layout(source_text)
    else:
        raise ValueError(f"Unsupported VBPL Word attachment format: {extension or '(no extension)'}")
    return f"{_clean_word_markdown(markdown)}\n", source_text


def _clean_word_markdown(markdown: str) -> str:
    markdown = re.sub(
        r"\n{3,}",
        "\n\n",
        markdown.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n"),
    ).strip()
    if not markdown:
        raise ValueError("VBPL Word attachment produced empty Markdown")
    return markdown


def _convert_docx(content: bytes) -> str:
    try:
        with zipfile.ZipFile(_bytes_file(content)) as archive:
            document = ET.fromstring(archive.read("word/document.xml"))
    except (KeyError, OSError, ET.ParseError, zipfile.BadZipFile) as error:
        raise ValueError("VBPL DOCX attachment is invalid or missing word/document.xml") from error

    body = document.find(f".//{_W}body")
    if body is None:
        raise ValueError("VBPL DOCX attachment has no document body")
    blocks = [_render_docx_block(child) for child in body]
    return "\n\n".join(block for block in blocks if block)


def _bytes_file(content: bytes) -> BinaryIO:
    from io import BytesIO

    return BytesIO(content)


def _render_docx_block(element: ET.Element) -> str:
    if element.tag == f"{_W}p":
        text = _render_docx_paragraph(element)
        properties = element.find(f"{_W}pPr/{_W}pStyle")
        style = properties.get(f"{_W}val", "") if properties is not None else ""
        if text and style.lower().startswith("heading"):
            level = re.search(r"\d+", style)
            if level is not None:
                return f"{'#' * min(int(level.group()), 6)} {text}"
        return text
    if element.tag == f"{_W}tbl":
        return _render_docx_table(element)
    return ""


def _render_docx_paragraph(paragraph: ET.Element) -> str:
    runs: list[tuple[bool, bool, list[str]]] = []
    for run in paragraph.iter(f"{_W}r"):
        run_properties = run.find(f"{_W}rPr")
        text_parts: list[str] = []
        for child in run:
            if child.tag == f"{_W}t":
                text_parts.append(child.text or "")
            elif child.tag == f"{_W}tab":
                text_parts.append("    ")
            elif child.tag in {f"{_W}br", f"{_W}cr"}:
                text_parts.append("\n")
        text = "".join(text_parts)
        if not text:
            continue
        bold = run_properties is not None and _has_enabled_property(run_properties, _BOLD)
        italic = run_properties is not None and _has_enabled_property(run_properties, _ITALIC)
        if runs and runs[-1][:2] == (bold, italic):
            runs[-1][2].append(text)
        else:
            runs.append((bold, italic, [text]))

    parts: list[str] = []
    for bold, italic, fragments in runs:
        text = "".join(fragments)
        if (bold or italic) and text.strip():
            # Run boundaries are formatting boundaries, not word boundaries.
            # Keep whitespace outside emphasis markers so Markdown remains valid.
            leading = text[: len(text) - len(text.lstrip())]
            trailing = text[len(text.rstrip()) :]
            core = text.strip()
            if bold:
                core = f"**{core}**"
            if italic:
                core = f"*{core}*"
            text = f"{leading}{core}{trailing}"
        parts.append(text)

    paragraph_text = "".join(parts).strip()
    if not paragraph_text:
        return ""
    if paragraph.find(f"{_W}pPr/{_W}numPr") is not None:
        return f"- {paragraph_text}"
    return paragraph_text


def _has_enabled_property(properties: ET.Element, tag: str) -> bool:
    value = properties.find(tag)
    return value is not None and value.get(f"{_W}val", "1") not in {"0", "false", "off"}


def _render_docx_table(table: ET.Element) -> str:
    rows: list[list[str]] = []
    for row in table.findall(f"{_W}tr"):
        cells: list[str] = []
        for cell in row.findall(f"{_W}tc"):
            paragraphs = [_render_docx_paragraph(paragraph) for paragraph in cell.findall(f"{_W}p")]
            cells.append("<br>".join(paragraph for paragraph in paragraphs if paragraph))
        if cells:
            rows.append(cells)
    if not rows:
        return ""

    column_count = max(map(len, rows))
    lines: list[str] = []
    for index, row in enumerate(rows):
        padded = row + [""] * (column_count - len(row))
        lines.append("| " + " | ".join(_escape_cell(cell) for cell in padded) + " |")
        if index == 0:
            lines.append("| " + " | ".join("---" for _ in range(column_count)) + " |")
    return "\n".join(lines)


def _escape_cell(value: str) -> str:
    return value.replace("|", r"\|")


def _normalize_legacy_layout(text: str) -> str:
    """Unwrap antiword's administrative layout without stripping legal tables or forms."""
    lines = unicodedata.normalize("NFC", text).splitlines()
    title = re.compile(r"THÔNG TƯ(?: LIÊN TỊCH)?|CHỈ THỊ|NGHỊ ĐỊNH|QUYẾT ĐỊNH|NGHỊ QUYẾT|LUẬT|PHÁP LỆNH")
    for index, line in enumerate(lines[:32]):
        label = line.strip().strip("|").strip()
        if not title.fullmatch(label):
            continue
        prefix = " ".join(lines[:index])
        if prefix.strip() and not (
            re.search(r"CỘNG H[ÒO][AÀ] XÃ HỘI|Độc lập\s*[-–]", prefix, re.I)
            and not re.search(r"\b(?:Căn cứ|Điều\s+\d|PHỤ LỤC|Mẫu số)\b", prefix, re.I)
        ):
            break
        lines = [label, "", *lines[index + 1:]]
        # Underlines in the title/subtitle only; not Markdown table separators.
        for pos in range(2, min(len(lines), 14)):
            if re.match(r"\s*(?:Căn cứ|Điều\s+\d|PHỤ LỤC|Mẫu số|\d+[.)])", lines[pos], re.I):
                break
            if re.fullmatch(r"\s*[-_*]{3,}\s*", lines[pos]):
                lines[pos] = ""
                break
        break

    # Only strip a terminal signature table. Never consume an attached form.
    end = len(lines)
    while end and (not lines[end - 1].strip() or lines[end - 1].strip().startswith("|")):
        end -= 1
    if re.search(
        r"^\s*\|?\s*(?:PHỤ LỤC\b|Mẫu số\b|Mẫu\s+\d+[a-z]?(?:[/.-][\w-]+)*\s*$)",
        "\n".join(lines),
        re.I | re.M,
    ):
        return "\n".join(lines)
    tail = [line.strip() for line in lines[end:] if line.strip()]
    if tail and all(re.match(r"^\|\s*\|", line) for line in tail) and any(
        re.search(r"\(đã ký\)", line, re.I) for line in tail
    ):
        return "\n".join(lines[:end])
    for pos in range(end, len(lines)):
        cells = [cell.strip() for cell in lines[pos].split("|") if cell.strip()]
        if cells and re.match(r"^(?:Nơi nhận\s*:|(?:KT|TM|TL|TUQ)\s*\.|(?:BỘ|THỨ) TRƯỞNG$)", cells[0], re.I):
            lines = lines[:pos]
            break
    return "\n".join(lines)


def _convert_legacy_doc(content: bytes, file_name: str, timeout_seconds: float) -> str:
    if not content.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ValueError(f"VBPL DOC attachment is not an OLE Word document: {file_name}")
    try:
        with tempfile.TemporaryDirectory(prefix="vbpl-doc-") as directory:
            document_path = Path(directory) / "source.doc"
            document_path.write_bytes(content)
            result = subprocess.run(
                ["antiword", "-t", str(document_path)],
                check=False,
                capture_output=True,
                timeout=timeout_seconds,
            )
            if result.returncode != 0 and b"UTF-8" not in result.stderr:
                # Retry with the UTF-8 mapping so legacy Vietnamese codepages
                # (TCVN3, VNI) are transcoded instead of passed through raw.
                retry = subprocess.run(
                    ["antiword", "-m", "UTF-8.txt", "-t", str(document_path)],
                    check=False,
                    capture_output=True,
                    timeout=timeout_seconds,
                )
                if retry.returncode == 0:
                    result = retry
    except FileNotFoundError as error:
        raise LegacyDocConverterUnavailableError(
            "Legacy VBPL .doc conversion requires antiword to be installed on the worker"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"Legacy VBPL .doc conversion timed out: {file_name}") from error

    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Legacy VBPL .doc conversion failed for {file_name}: {detail or result.returncode}")
    try:
        return result.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Legacy Vietnamese documents predate UTF-8; antiword without a UTF-8
        # mapping passes through the Windows Vietnamese codepage bytes.
        return result.stdout.decode("cp1258")
