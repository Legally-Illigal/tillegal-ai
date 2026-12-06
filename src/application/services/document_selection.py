"""Bounded lexical selection inside an already resolved source, never identity matching."""

import re

from src.applications.tillegal.agents.query.document import NUMBER, text_key


def select_chunks(rows, query, limit, char_cap=24000):
    query = query.split("mục tiêu:")[-1]
    query = NUMBER.sub("", text_key(query))
    stop = set(
        (
            "nội dung quy định về trong thông tư nghị luật quyết văn bản này là gì cho biết của bộ "
            "khoa học và công nghệ còn không hiệu lực được nguồn báo cáo mục tiêu"
        ).split()
    )
    words = [w for w in re.findall(r"\w+", query) if w not in stop]
    # Status questions need the commencement/implementation passage, not the preamble.
    if not words and "hiệu lực" in query:
        words = ["hiệu lực thi hành"]
    phrases = words + [" ".join(words[i : i + 2]) for i in range(len(words) - 1)]
    ranked = []
    status_goal = bool(re.search(r"(?:còn|hết|có)\s+hiệu lực|tình trạng hiệu lực", query))
    for row in rows:
        body = text_key(row["content"].split(">")[-1])
        score = sum(
            (1 + p.count(" ") * 4) * len(re.findall(r"(?<!\w)" + re.escape(p) + r"(?!\w)", body)) for p in phrases
        )
        if status_goal:
            if "hiệu lực thi hành" in body or re.search(
                r"(?:thông tư|nghị định|quyết định|nghị quyết|luật)(?: này)? có hiệu lực", body
            ):
                score += 1000
            else:
                continue
        locators = re.findall(r"\b(điều|khoản|điểm)\s+(\d+[a-zđ]?|[a-zđ])\b", query)
        if locators:
            if not all(
                re.search(r"\b" + kind + r"\s+" + re.escape(number) + r"(?!\w)", text_key(row["content"]))
                for kind, number in locators
            ):
                continue
            score += 100
        if score:
            ranked.append((score, row))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["ordinal"], str(pair[1]["id"])))
    chosen, size = [], 0
    for score, row in ranked:
        if len(chosen) >= min(limit, 10):
            break
        if size + len(row["content"]) <= char_cap:
            chosen.append(row)
            size += len(row["content"])
    return chosen
