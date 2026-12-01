"""Parse explicit lookup targets from the original user text."""

import re
import unicodedata
from dataclasses import dataclass

from src.applications.tillegal.agents.query.context import parse_context


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value or "").casefold().split())


@dataclass(frozen=True)
class ExactTarget:
    number: str
    article: str
    clause: str | None
    point: str | None
    document_type: str
    authority: str | None


def exact_target(question):
    text = unicodedata.normalize("NFC", question).strip()
    references, _ = parse_context(text)
    if any(sum(r.kind == kind for r in references) > 1 for kind in ("document", "article", "clause", "point")):
        return None
    by_kind = {r.kind: r for r in references}
    document = by_kind.get("document")
    article = by_kind.get("article")
    if not document or not article:
        return None

    def locator(kind):
        return normalized(by_kind[kind].text).split()[-1] if kind in by_kind else None

    if locator("point") and not locator("clause"):
        return None
    document_type = re.search(
        r"\b(quyết định|nghị định|thông tư(?: liên tịch)?|nghị quyết|luật|pháp lệnh|chỉ thị)\s+(?:số\s+)?$",
        text[: document.start],
        re.I,
    )
    if not document_type:
        return None
    tail = text[document.end :].strip().rstrip(".?").strip()
    authority = re.fullmatch(r"của\s+([^?;\n]+)", tail, re.I)
    if tail and not authority:
        return None
    return ExactTarget(
        document.text,
        locator("article"),
        locator("clause"),
        locator("point"),
        normalized(document_type[1]),
        normalized(authority[1]) if authority else None,
    )
