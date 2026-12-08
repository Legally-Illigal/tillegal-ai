"""Match legal locations without confusing Điều 2 with Điều 27 or 27a."""
import re


def matches_location(label: str, reference: str) -> bool:
    parts = re.findall(r"\b(điều|khoản|điểm)\s+(\w+)\b", label.casefold())
    if not parts:
        return bool(label.strip() and re.search(rf"(?<!\w){re.escape(label.strip())}(?!\w)", reference, re.I))
    tokens = [rf"\b{kind}\s+{re.escape(value)}\b" for kind, value in parts]
    separator = r"[\s,;:>/–-]+"
    return any(re.search(separator.join(order), reference, re.I) for order in (tokens, tokens[::-1]))


def matches_document(label: str, title: str) -> bool:
    label = label.casefold()
    title = title.casefold()
    codes = re.findall(r"\b\d+/\d{4}(?:/[\w-]+)?", label)
    if codes:
        return any(re.search(rf"(?<!\w){re.escape(code)}(?!\w)", title) for code in codes)
    if "vbhn" in label:
        return "sở hữu trí tuệ" in title and ("hợp nhất" in title or "vbhn" in title)
    if "sở hữu trí tuệ" in label or "shtt" in label:
        return ("luật" in title and "sở hữu trí tuệ" in title) or bool(
            re.search(r"\b(?:50/2005/QH11|36/2009/QH12|42/2019/QH14|07/2022/QH15|131/2025/QH15)\b", title, re.I)
        )
    return bool(label.strip() and label in title)
