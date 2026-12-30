"""Crawl and ingest VBPL documents by topic or keyword into Tillegal AI Service."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv

# Automatically load local .env for CLI convenience
load_dotenv()

from src.core.config import load_settings
from src.core.identifiers import new_id

SEARCH_URL = "https://vbpl.vn/"
USER_AGENT = "Tillegal-VBPL-Crawler/0.1"

# Danh mục 45 Chủ đề chuẩn hóa theo Bộ Pháp điển Việt Nam (Quyết định 1267/QĐ-TTg)
LEGAL_TOPICS: dict[int, dict[str, str]] = {
    1: {"name": "An ninh quốc gia", "query": "an ninh quốc gia"},
    2: {"name": "Bảo hiểm", "query": "bảo hiểm"},
    3: {"name": "Bưu chính, viễn thông", "query": "viễn thông"},
    4: {"name": "Bổ trợ tư pháp", "query": "bổ trợ tư pháp"},
    5: {"name": "Cán bộ, công chức, viên chức", "query": "công chức viên chức"},
    6: {"name": "Chính sách xã hội", "query": "chính sách xã hội"},
    7: {"name": "Chứng khoán", "query": "chứng khoán"},
    8: {"name": "Công nghệ thông tin", "query": "công nghệ thông tin"},
    9: {"name": "Dân số, gia đình, trẻ em", "query": "hôn nhân gia đình"},
    10: {"name": "Dân sự", "query": "dân sự"},
    11: {"name": "Doanh nghiệp, hợp tác xã", "query": "doanh nghiệp"},
    12: {"name": "Đấu thầu, đầu tư", "query": "đầu tư"},
    13: {"name": "Đất đai", "query": "đất đai"},
    14: {"name": "Địa giới hành chính", "query": "địa giới hành chính"},
    15: {"name": "Giáo dục, đào tạo", "query": "giáo dục"},
    16: {"name": "Giao thông, vận tải", "query": "giao thông"},
    17: {"name": "Hàng hải", "query": "hàng hải"},
    18: {"name": "Hàng không", "query": "hàng không"},
    19: {"name": "Hình sự", "query": "hình sự"},
    20: {"name": "Hộ tịch, quốc tịch, cư trú", "query": "cư trú"},
    21: {"name": "Khiếu nại, tố cáo", "query": "khiếu nại tố cáo"},
    22: {"name": "Khoa học, công nghệ", "query": "khoa học công nghệ"},
    23: {"name": "Lao động", "query": "lao động"},
    24: {"name": "Môi trường", "query": "môi trường"},
    25: {"name": "Năng lượng", "query": "năng lượng"},
    26: {"name": "Ngoại giao, điều ước quốc tế", "query": "ngoại giao"},
    27: {"name": "Nông nghiệp, nông thôn", "query": "nông nghiệp"},
    28: {"name": "Phòng cháy, chữa cháy", "query": "phòng cháy chữa cháy"},
    29: {"name": "Phòng ngừa, ứng phó thiên tai", "query": "thiên tai"},
    30: {"name": "Phòng, chống tham nhũng", "query": "phòng chống tham nhũng"},
    31: {"name": "Quốc phòng", "query": "quốc phòng"},
    32: {"name": "Sở hữu trí tuệ", "query": "sở hữu trí tuệ"},
    33: {"name": "Tài chính", "query": "tài chính"},
    34: {"name": "Tài nguyên nước, khoáng sản", "query": "khoáng sản"},
    35: {"name": "Thi hành án", "query": "thi hành án"},
    36: {"name": "Thông tin, báo chí, xuất bản", "query": "báo chí xuất bản"},
    37: {"name": "Thuế, phí, lệ phí", "query": "thuế"},
    38: {"name": "Thương mại", "query": "thương mại"},
    39: {"name": "Tiền tệ, ngân hàng", "query": "ngân hàng"},
    40: {"name": "Tố tụng dân sự", "query": "tố tụng dân sự"},
    41: {"name": "Tố tụng hình sự", "query": "tố tụng hình sự"},
    42: {"name": "Tố tụng hành chính", "query": "tố tụng hành chính"},
    43: {"name": "Tôn giáo, tín ngưỡng", "query": "tôn giáo"},
    44: {"name": "Y tế, dược", "query": "y tế"},
    45: {"name": "Xây dựng, quy hoạch, kiến trúc", "query": "xây dựng"},
}

logger = logging.getLogger("tillegal.topic_crawler")


@dataclass(frozen=True)
class VbplSearchResult:
    total: int
    page_number: int
    items: list[dict[str, object]]


def build_search_payload(
    keyword: str,
    page: int = 1,
    size: int = 10,
    option_doc: str = "all",
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, object]]:
    """Build the search payload for VBPL Next.js Server Action."""
    payload: dict[str, object] = {
        "pageNumber": page,
        "pageSize": size,
        "sortBy": "issueDate",
        "sortDirection": "desc",
        "groupVbpl": True,
        "keyword": keyword,
        "optionDoc": option_doc,
        "matchMode": "all_words",
    }
    if start is not None:
        payload["issueDateFrom"] = f"{start.isoformat()}T00:00:00"
    if end is not None:
        payload["issueDateTo"] = f"{end.isoformat()}T23:59:59.999"
    return [payload]


def fetch_vbpl_topic_page(
    keyword: str,
    page: int,
    size: int,
    search_action_id: str,
    option_doc: str = "all",
    start: date | None = None,
    end: date | None = None,
    timeout_seconds: float = 45,
) -> VbplSearchResult:
    """Send search request to VBPL Server Action and parse items."""
    payload = build_search_payload(keyword, page=page, size=size, option_doc=option_doc, start=start, end=end)
    headers = {
        "Accept": "text/x-component",
        "Content-Type": "text/plain;charset=UTF-8",
        "Next-Action": search_action_id,
        "Origin": SEARCH_URL.rstrip("/"),
        "Referer": SEARCH_URL,
        "User-Agent": USER_AGENT,
    }

    with httpx.Client(timeout=timeout_seconds, follow_redirects=False) as client:
        response = client.post(SEARCH_URL, headers=headers, content=json.dumps(payload))
        response.raise_for_status()
        body = response.text

    records: dict[str, object] = {}
    for line in body.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            try:
                records[key] = json.loads(value)
            except json.JSONDecodeError:
                continue

    root = records.get("0")
    result: object = None
    candidates: list[object] = []
    if isinstance(root, list):
        candidates.extend(root)
    elif isinstance(root, dict):
        # Newer VBPL deployments expose record 0 as a dict (e.g. {"a": "$@1", ...}).
        candidates.extend(root.values())
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.startswith("$@"):
            resolved = records.get(candidate[2:])
            if isinstance(resolved, dict) and isinstance(resolved.get("items"), list):
                result = resolved
                break
    if not isinstance(result, dict):
        raise ValueError("Unrecognized VBPL server action response; verify VBPL_SEARCH_ACTION_ID in .env")

    total = int(result.get("total", 0))
    items = list(result.get("items", []))
    return VbplSearchResult(total=total, page_number=page, items=items)


CENTRAL_ORGAN_KEYWORDS: tuple[str, ...] = (
    "quốc hội",
    "ủy ban thường vụ quốc hội",
    "chủ tịch nước",
    "chính phủ",
    "thủ tướng",
    "bộ ",
    "ngân hàng nhà nước",
    "thanh tra chính phủ",
    "kiểm toán nhà nước",
    "tòa án nhân dân tối cao",
    "viện kiểm sát nhân dân tối cao",
    "văn phòng chính phủ",
    "ủy ban dân tộc",
    "viện hàn lâm",
)


def matches_organ_filter(agency: str | None, title: str, organ_filter: str) -> bool:
    """Filter document by issuing agency: 'all', 'central-and-hanoi', 'central-only', 'hanoi-only'."""
    if organ_filter == "all":
        return True

    text_to_check = f"{agency or ''} {title}".lower()
    is_hanoi = "hà nội" in text_to_check
    is_central = any(kw in text_to_check for kw in CENTRAL_ORGAN_KEYWORDS)

    if organ_filter == "central-and-hanoi":
        return is_central or is_hanoi
    if organ_filter == "central-only":
        return is_central and not is_hanoi
    if organ_filter == "hanoi-only":
        return is_hanoi
    return True


TOPIC_CORE_KEYWORDS: dict[int, tuple[str, ...]] = {
    32: ("sở hữu trí tuệ", "sở hữu công nghiệp", "tác giả", "nhãn hiệu", "sáng chế", "tài sản trí tuệ", "kiểu dáng công nghiệp", "chỉ dẫn địa lý", "giống cây trồng", "bí mật kinh doanh"),
    11: ("doanh nghiệp", "đăng ký kinh doanh", "hộ kinh doanh", "hợp tác xã", "thành lập doanh nghiệp", "phá sản"),
    13: ("đất đai", "quy hoạch sử dụng đất", "bồi thường, hỗ trợ", "thu hồi đất", "giấy chứng nhận quyền sử dụng đất", "sổ đỏ", "giá đất"),
    37: ("thuế", "lệ phí", "hóa đơn", "thuế thu nhập", "thuế giá trị gia tăng", "quản lý thuế", "thuế tiêu thụ đặc biệt"),
    23: ("lao động", "hợp đồng lao động", "tiền lương", "bảo hiểm xã hội", "an toàn, vệ sinh lao động"),
    10: ("dân sự", "giao dịch dân sự", "hợp đồng", "thừa kế", "bồi thường thiệt hại"),
    38: ("thương mại", "thương mại điện tử", "xúc tiến thương mại"),
    39: ("ngân hàng", "tổ chức tín dụng", "tiền tệ", "ngoại hối"),
    45: ("xây dựng", "giấy phép xây dựng", "quản lý dự án đầu tư xây dựng", "công trình xây dựng"),
}


def is_core_document(topic_id: int | None, search_query: str, title: str) -> bool:
    """Check if title contains substantive legal keywords of the topic."""
    t = title.lower()
    if topic_id is not None and topic_id in TOPIC_CORE_KEYWORDS:
        return any(kw in t for kw in TOPIC_CORE_KEYWORDS[topic_id])
    return search_query.lower() in t


def resolve_topic(raw_input: str) -> tuple[int | None, str, str]:
    """Resolve user input to (topic_id, display_name, search_query)."""
    raw = raw_input.strip()
    if raw.isdigit():
        idx = int(raw)
        if idx in LEGAL_TOPICS:
            info = LEGAL_TOPICS[idx]
            return idx, f"Chủ đề {idx}: {info['name']}", info["query"]
    low = raw.lower()
    for idx, info in LEGAL_TOPICS.items():
        if low == info["name"].lower() or low == f"chủ đề {idx}".lower():
            return idx, f"Chủ đề {idx}: {info['name']}", info["query"]
    for idx, info in LEGAL_TOPICS.items():
        if low in info["name"].lower():
            return idx, f"Chủ đề {idx}: {info['name']}", info["query"]
    return None, raw, raw


def print_topics_catalog() -> None:
    """Print the standardized 45 topics of Vietnam Legal Codification."""
    print("=" * 80)
    print(" DANH MỤC 45 CHỦ ĐỀ PHÁP LUẬT CHUẨN HÓA (BỘ PHÁP ĐIỂN VIỆT NAM)")
    print("=" * 80)
    print(f" {'ID':<4} | {'Tên chủ đề':<35} | {'Từ khóa trọng tâm'}")
    print("-" * 80)
    for idx, info in sorted(LEGAL_TOPICS.items()):
        print(f" {idx:<4} | {info['name']:<35} | {info['query'][:35]}...")
    print("=" * 80)
    print("Bạn có thể cào trực tiếp theo ID chủ đề, ví dụ:")
    print("  uv run python scripts/crawl_vbpl_topic.py --topic 13 --max-docs 5 --dry-run   (Chủ đề 13: Đất đai)")
    print("  uv run python scripts/crawl_vbpl_topic.py --topic 37 --max-docs 5 --dry-run   (Chủ đề 37: Thuế, phí, lệ phí)")
    print("  uv run python scripts/crawl_vbpl_topic.py --topic 11 --max-docs 5 --dry-run   (Chủ đề 11: Doanh nghiệp)")
    print("=" * 80)


def create_ingestor():
    """Create the document ingestion service wired to Supabase."""
    from src.application.services.vbpl_document_ingestion_service import VbplDocumentIngestionService
    from src.application.services.vbpl_markdown_indexing_service import VbplMarkdownIndexingService
    from src.integrations.database.repositories.chunk_repository import ChunkRepository
    from src.integrations.database.repositories.dense_index_repository import DenseIndexRepository
    from src.integrations.database.repositories.parsed_document_repository import ParsedDocumentRepository
    from src.integrations.database.repositories.source_document_repository import SourceDocumentRepository
    from src.integrations.database.repositories.sparse_index_repository import SparseIndexRepository
    from src.integrations.database.session import create_supabase_client
    from src.integrations.database.supabase.storage import SupabaseObjectStorage

    settings = load_settings()
    if not settings.supabase.is_configured:
        raise ValueError("Supabase is not configured; check SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env")

    client = create_supabase_client(settings.supabase)
    markdown_indexer = VbplMarkdownIndexingService(
        ParsedDocumentRepository(client),
        ChunkRepository(client),
        DenseIndexRepository(client),
        settings.vbpl,
        sparse_indexes=SparseIndexRepository(client),
    )
    return VbplDocumentIngestionService(
        SourceDocumentRepository(client),
        SupabaseObjectStorage(client),
        settings=settings.vbpl,
        markdown_indexer=markdown_indexer.index,
    )


async def main_async(args: argparse.Namespace) -> int:
    if args.list_topics:
        print_topics_catalog()
        return 0

    if not args.topic:
        print("LỖI: Bạn cần chỉ định --topic <TÊN_HOẶC_ID_CHỦ_ĐỀ> hoặc dùng --list-topics để xem danh mục.", file=sys.stderr)
        return 1

    settings = load_settings()
    search_action_id = settings.vbpl.search_action_id
    if not search_action_id:
        print("LỖI: Chưa cấu hình VBPL_SEARCH_ACTION_ID trong file .env", file=sys.stderr)
        return 1

    topic_id, topic_display, search_query = resolve_topic(args.topic)
    if args.core_only:
        args.organs = "central-and-hanoi"

    print("=" * 70)
    print(f" CÀO DỮ LIỆU VBPL THEO CHỦ ĐỀ: {topic_display}")
    if search_query != topic_display:
        print(f" - Truy vấn tìm kiếm: '{search_query}'")
    print(f" - Phạm vi tìm kiếm: {args.scope.upper()} ('{args.scope}')")
    print(f" - Lọc cơ quan ban hành: {args.organs.upper()}")
    if args.core_only:
        print(" - Lọc văn bản quy phạm cốt lõi: BẬT (--core-only: loại bỏ 100% rác hành chính sự vụ)")
    print(f" - Số lượng văn bản tối đa: {args.max_docs}")
    if args.dry_run:
        print(" - Chế độ: DRY-RUN / PREVIEW (Chỉ liệt kê, không lưu vào database)")
    else:
        print(" - Chế độ: FULL INGESTION (Tải, parse Markdown, chunking, tạo Vector E5 & BM25)")
    print("=" * 70)

    # 1. Thu thập danh sách văn bản theo chủ đề
    discovered_items: list[dict[str, object]] = []
    page = 1
    page_size = min(50, args.max_docs)
    total_found = 0

    print("\n[1/2] Đang tìm kiếm văn bản từ VBPL...")
    while len(discovered_items) < args.max_docs:
        success = False
        for attempt in range(1, 4):
            try:
                print(f" -> Đang quét trang {page}...", end=" ", flush=True)
                search_res = await asyncio.to_thread(
                    fetch_vbpl_topic_page,
                    keyword=search_query,
                    page=page,
                    size=page_size,
                    search_action_id=search_action_id,
                    option_doc=args.scope,
                    start=args.issued_from,
                    end=args.issued_to,
                    timeout_seconds=args.timeout,
                )
                total_found = search_res.total
                items = search_res.items
                if not items:
                    print("Hết kết quả.")
                    success = True
                    break

                matched_in_page = 0
                for item in items:
                    agency = item.get("agencyName")
                    title = str(item.get("title") or "")
                    if not matches_organ_filter(agency, title, args.organs):
                        continue
                    if args.core_only and not is_core_document(topic_id, search_query, title):
                        continue
                    discovered_items.append(item)
                    matched_in_page += 1
                    if len(discovered_items) >= args.max_docs:
                        break

                print(f"Tìm thấy {len(items)} văn bản -> Giữ lại {matched_in_page} văn bản phù hợp (Tổng đã chọn: {len(discovered_items)}/{args.max_docs})")

                success = True
                break
            except Exception as e:
                if attempt < 3:
                    print(f"Lỗi thử lần {attempt}: {e}. Đang thử lại...", end=" ", flush=True)
                    await asyncio.sleep(2.0 * attempt)
                else:
                    print(f"\nLỗi khi tìm kiếm trang {page} sau 3 lần thử: {e}")
                    break

        if not success or (items is not None and not items) or len(discovered_items) >= total_found or len(discovered_items) >= args.max_docs:
            break
        page += 1
        await asyncio.sleep(args.pause)

    print(f"\n=> Đã chọn {len(discovered_items)}/{total_found} văn bản phù hợp.")
    if not discovered_items:
        print("Không tìm thấy văn bản nào với từ khóa trên.")
        return 0

    print("\nDanh sách văn bản tìm được:")
    if len(discovered_items) <= 20:
        for i, item in enumerate(discovered_items, 1):
            title = item.get("title", "Không có tiêu đề")
            issued = str(item.get("issueDate", ""))[:10]
            url = item.get("document_url", "")
            print(f" {i:2d}. [{issued}] {title}")
            print(f"     Link: {url}")
    else:
        for i in range(5):
            item = discovered_items[i]
            title = item.get("title", "Không có tiêu đề")
            issued = str(item.get("issueDate", ""))[:10]
            url = item.get("document_url", "")
            print(f" {i+1:2d}. [{issued}] {title}")
            print(f"     Link: {url}")
        print(f" ... và {len(discovered_items) - 10} văn bản khác ...")
        for i in range(len(discovered_items) - 5, len(discovered_items)):
            item = discovered_items[i]
            title = item.get("title", "Không có tiêu đề")
            issued = str(item.get("issueDate", ""))[:10]
            url = item.get("document_url", "")
            print(f" {i+1:2d}. [{issued}] {title}")
            print(f"     Link: {url}")

    if args.dry_run:
        print("\n[DRY-RUN] Hoàn thành bước kiểm tra. Không có dữ liệu nào được ghi vào database.")
        _save_report(args.topic, discovered_items, [], args.output_dir)
        return 0

    # 2. Thực hiện Ingestion vào database
    print("\n[2/2] Bắt đầu quá trình Ingestion & Indexing vào Supabase...")
    try:
        from src.application.services.vbpl_document_ingestion_service import SearchDocumentUrl
        ingestion_service = create_ingestor()
    except Exception as e:
        print(f"LỖI khởi tạo Ingestion Service: {e}", file=sys.stderr)
        return 1

    job_id = str(new_id())
    ingest_results: list[dict[str, object]] = []
    success_count = 0
    fail_count = 0

    for i, item in enumerate(discovered_items, 1):
        url = str(item.get("document_url", ""))
        title = str(item.get("title", ""))
        print(f"\n--- [{i}/{len(discovered_items)}] Xử lý: {title[:80]}... ---")
        print(f"URL: {url}")

        t0 = time.time()
        try:
            doc_url = SearchDocumentUrl(url=url, search_job_id=job_id)
            outcome = await ingestion_service.ingest(doc_url)
            elapsed = time.time() - t0

            indexing = outcome.get("markdown_indexing") or {}
            chunk_cnt = indexing.get("chunk_count", 0)
            embed_cnt = indexing.get("embedding_count", 0)
            sparse_cnt = indexing.get("sparse_chunk_count", 0)

            print(f" -> Thành công ({elapsed:.1f}s): {chunk_cnt} chunks | {embed_cnt} embeddings | {sparse_cnt} BM25 tokens")
            success_count += 1
            ingest_results.append({
                "url": url,
                "title": title,
                "status": "SUCCEEDED",
                "source_document_id": str(outcome.get("source_document_id", "")),
                "chunks": chunk_cnt,
                "embeddings": embed_cnt,
                "sparse_tokens": sparse_cnt,
                "elapsed_seconds": round(elapsed, 2),
            })
        except Exception as e:
            elapsed = time.time() - t0
            print(f" -> THẤT BẠI ({elapsed:.1f}s): {type(e).__name__} - {e}")
            fail_count += 1
            ingest_results.append({
                "url": url,
                "title": title,
                "status": "FAILED",
                "error": f"{type(e).__name__}: {e}",
                "elapsed_seconds": round(elapsed, 2),
            })

        # Nghỉ ngắn giữa các văn bản để không làm quá tải gateway VBPL
        await asyncio.sleep(args.pause)

    print("\n" + "=" * 70)
    print(" KẾT QUẢ CÀO & INGESTION THEO CHỦ ĐỀ:")
    print(f" - Tổng số văn bản xử lý: {len(discovered_items)}")
    print(f" - Thành công: {success_count}")
    print(f" - Thất bại: {fail_count}")
    print("=" * 70)

    report_path = _save_report(args.topic, discovered_items, ingest_results, args.output_dir)
    if report_path:
        print(f"\nBáo cáo chi tiết đã được lưu tại: {report_path}")

    return 0 if fail_count == 0 else 2


def _save_report(topic: str, discovered: list, results: list, output_dir: Path) -> Path | None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        safe_topic = "".join(c if c.isalnum() else "_" for c in topic)[:30]
        ts = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%Y%m%d_%H%M%S")
        file_path = output_dir / f"topic_crawl_{safe_topic}_{ts}.json"
        data = {
            "topic": topic,
            "created_at": datetime.now(ZoneInfo("UTC")).isoformat(),
            "discovered_count": len(discovered),
            "results_count": len(results),
            "discovered": discovered,
            "ingestion_results": results,
        }
        file_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return file_path
    except Exception as e:
        print(f"Không thể lưu file báo cáo: {e}")
        return None


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Cào và ingest văn bản pháp luật VBPL theo chủ đề chuẩn hóa (Bộ Pháp điển) hoặc từ khóa vào Tillegal AI Service.",
    )
    parser.add_argument(
        "--list-topics",
        "-l",
        action="store_true",
        help="Xem danh mục 45 chủ đề pháp luật chuẩn hóa của Bộ Pháp điển Việt Nam.",
    )
    parser.add_argument(
        "--topic",
        "-t",
        default=None,
        help="Tên chủ đề, số thứ tự chủ đề (1-45), hoặc từ khóa tự do (ví dụ: '13', 'Đất đai', '37', 'Thuế')",
    )
    parser.add_argument(
        "--max-docs",
        "-n",
        type=int,
        default=5,
        help="Số lượng văn bản tối đa cần lấy (mặc định: 5)",
    )
    parser.add_argument(
        "--scope",
        choices=["all", "title"],
        default="all",
        help="Phạm vi tìm kiếm từ khóa trên VBPL (mặc định: 'all')",
    )
    parser.add_argument(
        "--organs",
        choices=["central-and-hanoi", "central-only", "hanoi-only", "all"],
        default="central-and-hanoi",
        help="Lọc cơ quan ban hành: 'central-and-hanoi' (mặc định: chỉ cấp Trung ương và Hà Nội), 'central-only', 'hanoi-only', 'all'",
    )
    parser.add_argument(
        "--core-only",
        action="store_true",
        help="Chỉ lấy văn bản quy phạm pháp luật cốt lõi (tiêu đề gắn với chủ đề, cấp Trung ương & Hà Nội, loại bỏ 100% văn bản hành chính rác).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chế độ chạy thử: chỉ tìm kiếm và liệt kê danh sách văn bản, không lưu vào database.",
    )
    parser.add_argument(
        "--issued-from",
        type=lambda s: date.fromisoformat(s),
        default=None,
        help="Lọc ngày ban hành từ ngày (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--issued-to",
        type=lambda s: date.fromisoformat(s),
        default=None,
        help="Lọc ngày ban hành đến ngày (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=1.0,
        help="Thời gian nghỉ giữa các lượt tải tài liệu tính bằng giây (mặc định: 1.0s)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=45.0,
        help="Thời gian timeout khi gọi VBPL (mặc định: 45s)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/topic-crawls"),
        help="Thư mục lưu báo cáo kết quả (mặc định: data/topic-crawls)",
    )

    args = parser.parse_args(argv)
    if args.list_topics:
        print_topics_catalog()
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
