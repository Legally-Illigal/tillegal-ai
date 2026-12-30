from uuid import UUID

import pytest

from src.applications.tillegal.ingestion.crawler.parsers.legal_markdown import _split_content, parse_legal_markdown

_SOURCE_DOCUMENT_ID = UUID("00000000-0000-0000-0000-000000000001")


def test_pdf_preamble_citations_each_form_their_own_block() -> None:
    # PDF extraction emits single-newline lines with no blank-line paragraph
    # breaks; each "Căn cứ ..." citation unit must stay an intact block so
    # chunk splitting never cuts a citation in half.
    markdown = (
        "So: 58/2026/QD-UBND\n"
        "Căn cứ Hiến pháp nước Cộng hòa xã hội chủ nghĩa Việt Nam;\n"
        "Căn cứ Luật Tổ chức chính quyền địa phương ngày 19 tháng 6 năm 2025;\n"
        "Căn cứ Nghị định số 43/2017/NĐ-CP ngày 14 tháng 4 năm 2017 của Chính phủ quy định về\n"
        "thông tin, báo cáo trên môi trường điện tử;\n"
        "Theo đề nghị của Giám đốc Sở Nội vụ;\n"
        "QUYẾT ĐỊNH:\n"
        "**Điều 1. Phạm vi điều chỉnh**\n"
        "Nghị định này quy định về thông tin, báo cáo.\n"
    )
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị định thử")

    citation_blocks = [block for block in parsed.blocks if block.content.startswith("Căn cứ")]
    assert len(citation_blocks) == 3
    assert all(block.content.rstrip().endswith(";") for block in citation_blocks)
    wrapped = next(block for block in parsed.blocks if "43/2017" in block.content)
    assert "thông tin, báo cáo trên môi trường điện tử;" in wrapped.content


def test_pdf_article_body_directly_below_heading_is_chunked() -> None:
    # A heading line immediately followed by its body (no blank line, as PDF
    # extraction produces) must not swallow the body into the heading block,
    # which would drop the article content from retrieval entirely.
    markdown = "**Điều 1. Phạm vi điều chỉnh**\nNghị định này quy định về thông tin, báo cáo.\n"
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị định thử")

    heading_blocks = [block for block in parsed.blocks if block.block_type == "heading"]
    body_blocks = [block for block in parsed.blocks if block.block_type == "paragraph"]
    assert len(heading_blocks) == 1 and heading_blocks[0].content == "Điều 1: Phạm vi điều chỉnh"
    assert any("Nghị định này quy định" in block.content for block in body_blocks)
    assert any("Nghị định này quy định" in chunk.content for chunk in parsed.chunks)
    assert any("Điều 1" in chunk.metadata["breadcrumb"] for chunk in parsed.chunks)


def test_clause_points_merge_into_one_clause_level_chunk() -> None:
    # Sibling points ((a), (b), ...) of one clause must produce a single
    # clause-level chunk instead of one near-empty chunk per point.
    points = "\n".join(f"{letter}) Tiêu chí đánh giá số {index}." for index, letter in enumerate("abcdđ", 1))
    markdown = f"**Điều 1. Tiêu chí đánh giá**\n1. Tiêu chí đánh giá bao gồm:\n{points}\n"
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị quyết thử")

    point_chunks = [chunk for chunk in parsed.chunks if "Tiêu chí đánh giá bao gồm" in chunk.content]
    assert len(point_chunks) == 1
    chunk = point_chunks[0]
    assert "Khoản 1" in chunk.metadata["breadcrumb"]
    assert "Điểm" not in chunk.metadata["breadcrumb"]
    assert chunk.node_id.endswith("clause-1")
    assert chunk.metadata["context_block_ids"] == []
    for letter in "abcdđ":
        assert f"{letter})" in chunk.content


def test_merged_clause_group_splits_at_point_boundaries() -> None:
    # When the merged group exceeds the token cap, splitting must break at
    # point boundaries so no point is cut in half.
    sentence = "Nội dung tiêu chí đánh giá hiệu quả sau hỗ trợ."
    points = [f"{letter}) {sentence} {sentence} {sentence} {sentence} {sentence}." for letter in "abcdefgh"]
    markdown = "**Điều 1. Tiêu chí**\n\n1. Tiêu chí bao gồm:\n\n" + "\n\n".join(points) + "\n"
    parsed = parse_legal_markdown(
        markdown,
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Nghị quyết thử",
        max_chunk_tokens=120,
    )

    point_chunks = [
        chunk for chunk in parsed.chunks if chunk.metadata["breadcrumb"].endswith("Khoản 1")
    ]
    assert len(point_chunks) >= 2
    bodies = [chunk.content.split("> Khoản 1 > ", 1)[1] for chunk in point_chunks]
    for letter in "abcdefgh":
        full_point = f"{letter}) {sentence} {sentence} {sentence} {sentence} {sentence}."
        containing = [body for body in bodies if full_point in body]
        assert len(containing) == 1, f"point {letter}) split across chunks"


def test_table_between_points_still_breaks_the_group() -> None:
    # A table block must never be merged into the surrounding point group.
    markdown = (
        "**Điều 1. Tiêu chí**\n\n"
        "1. Tiêu chí bao gồm:\n\n"
        "a) Doanh thu phát sinh.\n\n"
        "| Hạng mục | Giá trị |\n"
        "| --- | --- |\n"
        "| Doanh thu | 100 |\n\n"
        "b) Số lượng người dùng.\n"
    )
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị quyết thử")

    table_chunks = [chunk for chunk in parsed.chunks if chunk.chunk_type == "table"]
    assert len(table_chunks) == 1
    point_chunk = next(chunk for chunk in parsed.chunks if "a) Doanh thu phát sinh." in chunk.content)
    assert "b) Số lượng người dùng." not in point_chunk.content
    assert any("b) Số lượng người dùng." in chunk.content for chunk in parsed.chunks)


def test_pdf_preamble_blocks_group_into_one_chunk() -> None:
    # Consecutive preamble blocks stay grouped as a single chunk; splitting a
    # long preamble breaks at citation boundaries, never inside a citation.
    citations = (
        "Căn cứ Luật Một ngày 01 tháng 01 năm 2025;",
        "Căn cứ Luật Hai ngày 02 tháng 02 năm 2025;",
        "Căn cứ Nghị định số 10/2025/NĐ-CP quy định chi tiết;",
    )
    markdown = "\n".join(citations) + "\n**Điều 1. Sửa đổi**\nSửa đổi điểm a khoản 1 Điều 2.\n"
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị định thử")

    # Every citation survives intact inside exactly one chunk (never split
    # across two chunks).
    for citation in citations:
        containing = [chunk for chunk in parsed.chunks if citation in chunk.content]
        assert len(containing) == 1, citation


def test_prose_starting_with_phan_mo_ta_is_not_a_roman_part_heading():
    parsed = parse_legal_markdown(
        "**Điều 12. Tài liệu**\n\n7. Nội dung bản mô tả:\n\n"
        "Phần mô tả phải bao gồm các nội dung sau đây:\n\na) Tên giải pháp.\n\n"
        "**Điều 20. Đánh giá**\n\n1. Nội dung đánh giá.",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Văn bản thử",
    )
    assert not any(node.kind == "part" for node in parsed.nodes)
    assert any(
        "Điều 12" in chunk.metadata["breadcrumb"]
        and "Khoản 7" in chunk.metadata["breadcrumb"]
        and "Phần mô tả" in chunk.content
        for chunk in parsed.chunks
    )


def test_real_roman_and_numeric_section_headings_are_retained():
    parsed = parse_legal_markdown(
        "**Phần IV. QUY ĐỊNH**\n\n**Chương II**\n\n**Mục 1. NỘI DUNG**\n\n**Điều 1. Phạm vi**\n\n1. Nội dung.",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Văn bản thử",
    )
    assert any(node.kind == "part" and node.label.startswith("Phần IV") for node in parsed.nodes)
    assert any(node.kind == "section" and node.label.startswith("Mục 1") for node in parsed.nodes)


def test_signature_table_chunks_remove_layout_but_preserve_source_block() -> None:
    table = (
        "| ĐẠI DIỆN BÊN CUNG CẤP<br>DỊCH VỤ ĐÀO TẠO<br>[ký tên, đóng dấu (nếu có)] | | "
        "ĐẠI DIỆN CƠ QUAN<br/>HỖ TRỢ<BR />[ký tên, đóng dấu] |\n| --- | --- | --- |"
    )
    parsed = parse_legal_markdown(table, source_document_id=_SOURCE_DOCUMENT_ID, title="Mẫu")
    assert parsed.blocks[0].content == table
    assert parsed.blocks[0].block_type == "table"
    assert len(parsed.chunks) == 1
    chunk = parsed.chunks[0]
    assert chunk.chunk_type == "table"
    assert chunk.block_id == parsed.blocks[0].block_id
    assert "ĐẠI DIỆN BÊN CUNG CẤP DỊCH VỤ ĐÀO TẠO [ký tên, đóng dấu (nếu có)]" in chunk.content
    assert "ĐẠI DIỆN CƠ QUAN HỖ TRỢ [ký tên, đóng dấu]" in chunk.content
    assert all(marker not in chunk.content for marker in ("<br", "<BR", "---", "|"))
    assert chunk.metadata["table_headers"] == []


def test_data_table_chunks_keep_headers_literal_pipes_and_token_limit() -> None:
    table = "| Loại | Mô tả |\n| :--- | ---: |\n| | |\n| A\\|B | " + "nội dung " * 60 + " |"
    parsed = parse_legal_markdown(
        table,
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Bảng",
        token_counter=lambda s: len(s.split()),
        max_chunk_tokens=32,
    )
    assert len(parsed.chunks) > 1
    assert all(len(c.content.split()) <= 32 for c in parsed.chunks)
    assert all("Cột: Loại; Mô tả" in c.content for c in parsed.chunks)
    assert "Loại: A|B" in parsed.chunks[0].content
    assert all("---" not in c.content and c.chunk_type == "table" for c in parsed.chunks)
    bodies = [c.content.split("Cột: Loại; Mô tả\n", 1)[1] for c in parsed.chunks]
    assert " ".join(bodies).split() == ("Loại: A|B; Mô tả: " + "nội dung " * 60).split()
    assert all(c.metadata["block_ids"] == [parsed.blocks[0].block_id] for c in parsed.chunks)


def test_empty_and_separator_only_tables_do_not_create_chunks() -> None:
    parsed = parse_legal_markdown(
        "Nội dung thật.\n\n|----|\n\n| | |\n| --- | --- |",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Văn bản",
    )
    assert len(parsed.chunks) == 1
    assert parsed.chunks[0].content.endswith("Nội dung thật.")
    assert len(parsed.blocks) == 3


def test_merged_clause_points_share_one_clause_level_chunk() -> None:
    parsed = parse_legal_markdown(
        "**Điều 1. Hệ số**\n\n1. Các hệ số:\n\na) Hệ số gốc:\n\n"
        "Loại I: 3.\n\nLoại II: 2.\n\nb) Hệ số khác.\n\n**Điều 2. Khác**\n\nNội dung.",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Quyết định",
    )
    chunk = next(c for c in parsed.chunks if c.node_id == "article-1-clause-1")
    # The clause lead and both sibling points live in one clause-level chunk.
    assert "1. Các hệ số:" in chunk.content
    assert "a) Hệ số gốc:\n\nLoại I: 3.\n\nLoại II: 2." in chunk.content
    assert "b) Hệ số khác." in chunk.content
    assert chunk.metadata["breadcrumb"].endswith("Khoản 1")
    assert chunk.metadata["context_block_ids"] == []
    assert chunk.block_id == chunk.metadata["block_ids"][0]
    assert len(parsed.blocks) > len(parsed.chunks)


def test_split_prefers_complete_sentences_and_preserves_all_words() -> None:
    sentences = ["Alpha " + "word " * 8 + ".", "Beta " + "word " * 8 + ".", "Gamma " + "word " * 8 + "."]
    text = " ".join(sentences)
    parts = _split_content("Title > ", text, lambda s: len(s.split()), 24)
    assert parts == [" ".join(sentences[:2]), sentences[2]]
    long_sentence = " ".join(f"word{i}" for i in range(55))
    parts = _split_content("Title > ", long_sentence, lambda s: len(s.split()), 24)
    assert " ".join(parts) == long_sentence
    assert all(len(("Title > " + part).split()) <= 24 for part in parts)


def test_split_hard_slices_unbreakable_run_instead_of_failing() -> None:
    parts = _split_content("", "x" * 30, len, 24)
    assert "".join(parts) == "x" * 30
    assert all(len(part) <= 24 for part in parts)
    # A URL-like run embedded in a sentence is sliced, not dropped.
    text = "Xem chi tiết tại " + "y" * 60 + " để biết thêm."
    parts = _split_content("Title > ", text, len, 24)
    assert "".join(part.replace(" ", "") for part in parts) == text.replace(" ", "")
    assert all(len("Title > " + part) <= 24 for part in parts)


def test_split_truncates_oversized_breadcrumb() -> None:
    prefix = "Mức " * 40
    parts = _split_content(prefix, "nội dung pháp lý", lambda s: len(s.split()), 24)
    # Every word survives; each emitted piece fits within the budget even with
    # the truncated breadcrumb prefix.
    assert " ".join(parts) == "nội dung pháp lý"
    assert all(len(part.split()) <= 24 for part in parts)


def test_appendix_forms_do_not_inherit_main_chapter_or_previous_form_article() -> None:
    markdown = (
        "**Chương VII**\n\n**Điều 21. Hiệu lực**\n\n1. Nội dung.\n\n"
        "**Điều 22. Thi hành**\n\n2. Trách nhiệm.\n\n**PHỤ LỤC**\n\n"
        "1. Mẫu số 1: Danh mục mẫu.\n\nMẫu số 1\n\n**QUYẾT ĐỊNH**\n\n"
        "**Điều 3.** Thi hành mẫu thứ nhất.\n\n**QUYẾT ĐỊNH**\n\n"
        "**Về việc cử Trưởng đoàn**\n\n**QUYẾT ĐỊNH:**\n\n"
        "**Điều 1.** Cử Trưởng đoàn.\n\n**Điều 3.** Thi hành mẫu thứ hai.\n\n"
        "**PHỤ LỤC II**\n\nMẫu số 2\n\n**Chương I**\n\n**Điều 1. Phạm vi**"
    )
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Thông tư")
    nodes = {node.node_id: node for node in parsed.nodes}
    assert {node.label for node in parsed.nodes if node.parent_node_id == "chapter-vii"} == {
        "Điều 21: Hiệu lực",
        "Điều 22: Thi hành",
    }
    assert nodes["appendix-1-attachment-1"].label == "Mẫu số 1"
    target = next(block for block in parsed.blocks if block.content == "Về việc cử Trưởng đoàn")
    assert target.node_id == "appendix-1-attachment-2"
    assert nodes["appendix-1-attachment-2-article-3"].parent_node_id == target.node_id
    chunk = next(chunk for chunk in parsed.chunks if chunk.block_id == target.block_id)
    assert "PHỤ LỤC" in chunk.content and "QUYẾT ĐỊNH" in chunk.content
    assert "Chương VII" not in chunk.content and "Điều 3" not in chunk.content
    assert nodes["appendix-2-attachment-1-chapter-i"].parent_node_id == "appendix-2-attachment-1"
    assert markdown[target.start_offset : target.end_offset] == "**Về việc cử Trưởng đoàn**"


def test_named_appendices_and_form_codes_preserve_scope_across_mastheads() -> None:
    markdown = (
        "**Chương VII**\n\n**Điều 22. Thi hành**\n\n**PHỤ LỤC I. BIỂU MẪU**\n"
        "Mẫu số 01/ABC\n\n| Cơ quan | Quốc hiệu |\n| --- | --- |\n\n"
        "**QUYẾT ĐỊNH**\n\n**Điều 1.** Nội dung mẫu một.\n\n"
        "**PHỤ LỤC II: DANH MỤC**\n\nMẫu số 02/ABC\n\nNội dung mẫu hai."
    )
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Thông tư")
    containers = [node for node in parsed.nodes if node.kind in {"appendix", "attachment"}]
    assert [node.label for node in containers] == [
        "PHỤ LỤC I. BIỂU MẪU",
        "Mẫu số 01/ABC",
        "PHỤ LỤC II: DANH MỤC",
        "Mẫu số 02/ABC",
    ]
    article = next(node for node in parsed.nodes if node.node_id.endswith("article-1"))
    assert article.parent_node_id == "appendix-1-attachment-1"
    assert next(b for b in parsed.blocks if b.content == "Nội dung mẫu hai.").node_id == "appendix-2-attachment-1"


def test_wrapped_points_keep_continuations_tables_and_chunk_context() -> None:
    markdown = (
        "**Điều 4. Phân bổ vốn**\n1. Tiêu chí:\na) Nội dung\n"
        "tiếp nối.\n\nHệ số gốc:\n\nXã loại I: 3,0.\n\n"
        "| Loại | Hệ số |\n| --- | --- |\n| I | 3 |\n\n"
        "b) Điểm khác.\n\n2. Khoản tiếp theo.\n\nGiải thích khoản.\n\n"
        "**Điều 5. Thi hành**\n\nNội dung Điều 5."
    )
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Nghị quyết")
    wrapped = next(block for block in parsed.blocks if block.content == "a) Nội dung tiếp nối.")
    assert markdown[wrapped.start_offset : wrapped.end_offset] == "a) Nội dung\ntiếp nối."
    for content in ("Hệ số gốc:", "Xã loại I: 3,0."):
        block = next(block for block in parsed.blocks if block.content == content)
        assert block.node_id == "article-4-clause-1-point-a"
    # Wrapped continuations stay inside the merged clause-level chunk; the
    # interleaved table still gets its own chunk keyed to point a.
    merged = next(chunk for chunk in parsed.chunks if chunk.node_id == "article-4-clause-1")
    assert "a) Nội dung tiếp nối." in merged.content
    assert "Hệ số gốc:" in merged.content and "Xã loại I: 3,0." in merged.content
    assert merged.metadata["breadcrumb"].endswith("Khoản 1")
    assert any(chunk.chunk_type == "table" and "Điểm a" in chunk.metadata["breadcrumb"] for chunk in parsed.chunks)
    assert next(block for block in parsed.blocks if block.block_type == "table").node_id == wrapped.node_id
    explanation = next(block for block in parsed.blocks if block.content == "Giải thích khoản.")
    assert explanation.node_id == "article-4-clause-2"
    assert next(block for block in parsed.blocks if block.content == "Nội dung Điều 5.").node_id == "article-5"


@pytest.mark.parametrize("marker", ["**", "__"])
@pytest.mark.parametrize("separator", [" ", "\n"])
def test_article_number_only_heading_preserves_searchable_body(marker: str, separator: str) -> None:
    body = "Ban hành kèm theo Quyết định này Quy chế làm việc."
    markdown = f"{marker}Điều 1.{marker}{separator}{body}\nDòng tiếp nối."
    parsed = parse_legal_markdown(markdown, source_document_id=_SOURCE_DOCUMENT_ID, title="Quyết định")
    article = next(node for node in parsed.nodes if node.kind == "article")
    assert article.label == "Điều 1"
    heading = next(block for block in parsed.blocks if block.block_type == "heading")
    # Inline "Điều 1. body" keeps the raw label; a heading alone on its line
    # normalizes to the node label without the trailing period.
    assert heading.content in {"Điều 1.", "Điều 1"}
    paragraph = next(block for block in parsed.blocks if block.block_type == "paragraph")
    assert paragraph.content.startswith(body)
    assert paragraph.node_id == article.node_id
    assert article.heading_block_id == heading.block_id
    assert markdown[heading.start_offset : heading.end_offset] == f"{marker}Điều 1.{marker}"
    assert any(chunk.block_id == paragraph.block_id and body in chunk.content for chunk in parsed.chunks)


@pytest.mark.parametrize("heading", ["**Điều 7. Trách nhiệm**", "**Điều 7.** **Trách nhiệm**"])
def test_full_article_title_remains_a_heading(heading: str) -> None:
    parsed = parse_legal_markdown(
        heading + "\n\n1. Nội dung khoản.", source_document_id=_SOURCE_DOCUMENT_ID, title="Quy chế"
    )
    assert parsed.blocks[0].block_type == "heading"
    assert parsed.blocks[0].content == "Điều 7: Trách nhiệm"
    assert [block.block_type for block in parsed.blocks] == ["heading", "clause"]


@pytest.mark.parametrize("marker", ["đ", "Đ"])
def test_point_d_stroke_has_distinct_id_and_correct_order(marker: str) -> None:
    parsed = parse_legal_markdown(
        f"Điều 1. Trách nhiệm\n\n1. Nhiệm vụ:\n\nd) Nội dung d\n\n{marker}) Nội dung đ\n\ne) Nội dung e",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Quy chế",
    )
    points = [node for node in parsed.nodes if node.kind == "point"]
    assert [node.node_id for node in points] == [f"article-1-clause-1-point-{suffix}" for suffix in ("d", "dd", "e")]
    assert [node.label for node in points] == ["Điểm d", "Điểm đ", "Điểm e"]
    assert [node.ordinal for node in points] == [3, 4, 5]
    point_dd = points[1]
    assert point_dd.parent_node_id == "article-1-clause-1"
    assert any(block.node_id == point_dd.node_id and block.content == "đ) Nội dung đ" for block in parsed.blocks)
    # All sibling points merge into one clause-level chunk ordered d → đ → e.
    merged = next(chunk for chunk in parsed.chunks if chunk.node_id == "article-1-clause-1")
    assert "Điểm đ" not in merged.metadata["breadcrumb"]
    assert merged.content.index("d) Nội dung d") < merged.content.index("đ) Nội dung đ") < merged.content.index(
        "e) Nội dung e"
    )


def test_parses_legal_hierarchy_and_builds_breadcrumb_chunks() -> None:
    markdown = """# NGHỊ ĐỊNH

## Chương I. QUY ĐỊNH CHUNG

### Điều 1. Phạm vi điều chỉnh

1. Nghị định này quy định về hồ sơ điện tử.

a) Áp dụng đối với cơ quan nhà nước.

## Chương II. TIẾP NHẬN HỒ SƠ

### Điều 2. Thời hạn

2. Cơ quan tiếp nhận xử lý hồ sơ trong thời hạn quy định.
"""

    parsed = parse_legal_markdown(
        markdown,
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Nghị định số 25/2026/NĐ-CP",
    )
    nodes = {node.node_id: node for node in parsed.nodes}
    chunks = [chunk.content for chunk in parsed.chunks]

    assert nodes["chapter-i"].kind == "chapter"
    assert nodes["chapter-i-article-1"].parent_node_id == "chapter-i"
    assert nodes["chapter-i-article-1-clause-1"].parent_node_id == "chapter-i-article-1"
    assert nodes["chapter-i-article-1-clause-1-point-a"].parent_node_id == "chapter-i-article-1-clause-1"
    assert any(
        chunk.startswith(
            "Nghị định số 25/2026/NĐ-CP > Chương I. QUY ĐỊNH CHUNG > Điều 1: Phạm vi điều chỉnh > Khoản 1 > "
        )
        for chunk in chunks
    )
    # The clause lead and its point merge into one clause-level chunk.
    assert any(
        chunk.startswith(
            "Nghị định số 25/2026/NĐ-CP > Chương I. QUY ĐỊNH CHUNG > Điều 1: Phạm vi điều chỉnh > Khoản 1 > 1. "
        )
        and "a) Áp dụng đối với cơ quan nhà nước." in chunk
        for chunk in chunks
    )
    assert all(chunk.content_sha256 for chunk in parsed.chunks)
    assert parsed.structure.content_sha256


def test_splits_long_block_to_fit_configured_token_limit() -> None:
    markdown = "## Chương I. QUY ĐỊNH CHUNG\n\n### Điều 1. Phạm vi\n\n1. " + " ".join(f"từ{i}" for i in range(60))

    def count_tokens(value: str) -> int:
        return len(value.split())

    parsed = parse_legal_markdown(
        markdown,
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Nghị định",
        token_counter=count_tokens,
        max_chunk_tokens=32,
    )

    assert len(parsed.chunks) > 1
    assert all(count_tokens(chunk.content) <= 32 for chunk in parsed.chunks)
    assert all(chunk.block_id is not None for chunk in parsed.chunks)


def test_reports_when_no_article_heading_is_detected() -> None:
    parsed = parse_legal_markdown(
        "Một nội dung chưa có heading điều.",
        source_document_id=_SOURCE_DOCUMENT_ID,
        title="Văn bản",
    )

    assert parsed.structure.issues == [{"code": "no_articles_detected", "message": "No Điều headings were recognized."}]
