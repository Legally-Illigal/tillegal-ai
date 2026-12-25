"""Docker-backed conversion fallbacks for legacy DOC and scanned PDF sources.

The worker normally converts attachments with locally installed tools
(antiword for .doc, pdfplumber for PDF text layers). Machines without
antiword, or PDFs without a text layer (scanned images), fall back to a
small helper container (`docker/vbpl-parser/Dockerfile`) that ships antiword
and ocrmypdf with Vietnamese tesseract data.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


class DockerParserUnavailableError(RuntimeError):
    """Raised when the docker CLI or the parser image is not available."""


def docker_available(image: str = "vbpl-parser:1.0") -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "image", "inspect", image],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def convert_doc_via_docker(content: bytes, image: str, timeout_seconds: float) -> str:
    """Extract text from a legacy OLE .doc file with antiword inside docker."""
    with tempfile.TemporaryDirectory(prefix="vbpl-doc-docker-") as directory:
        source = Path(directory) / "source.doc"
        source.write_bytes(content)
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{directory}:/data",
                image,
                "antiword",
                # Map the document's legacy charset (TCVN3/VNI-era Vietnamese)
                # onto UTF-8; without it antiword passes raw codepage bytes.
                "-m",
                "UTF-8.txt",
                "-t",
                "/data/source.doc",
            ],
            check=False,
            capture_output=True,
            timeout=timeout_seconds,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Docker antiword failed: {detail or result.returncode}")
        try:
            return result.stdout.decode("utf-8-sig")
        except UnicodeDecodeError:
            return result.stdout.decode("cp1258")


def ocr_pdf_via_docker(content: bytes, image: str, timeout_seconds: float) -> str:
    """OCR a scanned PDF in docker and return the recognized plain text."""
    with tempfile.TemporaryDirectory(prefix="vbpl-pdf-ocr-") as directory:
        source = Path(directory) / "source.pdf"
        source.write_bytes(content)
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{directory}:/data",
                image,
                "ocrmypdf",
                "--force-ocr",
                "-l",
                "vie",
                "--sidecar",
                "/data/ocr.txt",
                "/data/source.pdf",
                "/data/out.pdf",
            ],
            check=False,
            capture_output=True,
            timeout=timeout_seconds,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Docker ocrmypdf failed: {detail or result.returncode}")
        text = (Path(directory) / "ocr.txt").read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            raise ValueError(f"Docker OCR produced no text: {source.name}")
        return text
