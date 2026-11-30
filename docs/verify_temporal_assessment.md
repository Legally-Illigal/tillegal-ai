# Kiểm tra hiệu lực theo ngày: phạm vi thực tế

Baseline code: 2fb309e, branch feature/query-summary-orchestrator.
Working tree có các thay đổi hiển thị và Summary retry của người dùng; chúng được
giữ ngoài commit temporal. Không gọi model/API/website/database live hoặc đọc .env.

## Nguyên nhân đã xác nhận

Artifact TL-17-05 tại tmp/multiround-runs/multi-f4b3aeb0a6324891b2d9d49b2fa598b4:
Judge SUFFICIENT, hai claims content_supported=true. Bốn native evidence có URL,
nhưng issued_on, effective_from, effective_to, effect_status_reported,
source_snapshot_id đều null. Expanded candidates UNKNOWN_RELATION với
SOURCE_SNAPSHOT_ID_UNKNOWN; expanded assessment NOT_EVALUATED.

Đường dữ liệu hiện có:
1. vbpl_document.py parse attributes issueDate/effFrom/effTo/effStatus.
2. vbpl_document_ingestion_service.py truyền ngày/trạng thái vào SourceDocumentWrite.
3. source_document_repository.py serialize JSON vào upsert_source_document RPC.
   Migration 20261109220000 dùng COALESCE cho ngày/trạng thái để không ghi null đè dữ liệu.
4. Retrieval hydrate source row, giữ ngày trong UnifiedEvidence/native evidence.
5. Judge adapter nhận ngày nhưng chủ động đặt temporal_status UNKNOWN và
   document_version_id null. Summary citations giữ source_metadata, native carrier
   giữ đầy đủ các trường typed để temporal assessment mới sử dụng trực tiếp.
6. Verify cũ initial_dimensions luôn UNKNOWN cho temporal_validity/legal_version;
   validator policy v1 cấm report tự nâng gates, chưa có resolver chứng cứ.

Không thấy bằng chứng mapping làm mất typed ngày từ native evidence. Không thể
chốt nguyên nhân metadata null ở bản ghi live: có thể bản cũ chưa backfill hoặc
nguồn không cung cấp giá trị. Artifact không đủ phân biệt các khả năng đó.
Không sửa parser/ingestion/migration, không tự backfill.
Riêng snapshot: ingestion hiện không truyền source_snapshot_id vào SourceDocumentWrite,
nên nguồn mới theo đường này dùng default null; upsert chỉ giữ snapshot cũ nếu đã có.
Chưa có cơ chế tạo snapshot identity hợp lệ trong đường ingest này. status_observed_at
có cột storage nhưng DTO/UnifiedEvidence chưa truyền trường quan sát đó như một
chứng cứ độc lập. Không lấy collected_at để thay hoặc coi đó là xác nhận hiệu lực.

Nguồn vẫn được Search nhận vì điều kiện ngày nullable: null không bị loại;
_check_eligibility áp dụng inclusive bounds nếu có, _evidence_warnings cảnh báo
TEMPORAL_METADATA_INCOMPLETE nếu một đầu null. Đây là lọc metadata, không chứng
minh hiệu lực pháp lý. Warning giữ nguyên: Search chưa có authenticated proof về
khoảng mở nên không thể tự bỏ cảnh báo. Source snapshot null là vấn đề riêng;
không tạo snapshot hoặc phiên bản pháp lý từ content hash/timestamp.

## Implementation và contracts mới

- verify/temporal.py: TemporalTarget, TemporalProof, TemporalAssessment và pure
  compare_metadata / assess_temporal / assess_bound.
- verify/temporal_report.py: TemporalVerifyAgent, TemporalAccumulatedVerifyAgent,
  typed TemporalReport / ExpandedTemporalReport và validation/projection.
- verify/integration.py: dispatch version mới, temporal_resolver/temporal_now
  cho replay có trust dependency, hiển thị riêng metadata và legal verdict.
- verify/recovery_policy.py: temporal FAIL dừng, không dùng Search sửa hiệu lực.
- scripts/run_multiround.py: --check-temporal opt-in; cần --with-verify.
- examples/verify_temporal_offline.py, tests/graph/test_verify_temporal.py và
  tests/fixtures/verify_temporal_tl1705.json: fixtures offline, không có real IDs/secrets.

Report schema verify-temporal-v1 bọc base_report nguyên bản verify-v1 hoặc
verify-expanded-v1. Top-level fields là projection xác định lại từ base và
temporal assessments; base verdict giữ độc lập, không sửa bound Summary.
Hai biến thể dùng Pydantic extra=forbid, frozen, strict. Binding giữ base binding,
thêm temporal_policy_version=1 và hash toàn assessment. Full temporal report giới
hạn 4 MB; base intake và limits claim/citation/context vẫn hoạt động.
Legacy report giữ nguyên schema/semantics, không tự reinterpret là temporal report.
Không đổi version envelope hoặc routing graph, budgets/retry/deadline.

Ví dụ lược đồ minh họa, không phải JSON report đầy đủ:

```json
{
  "schema_version": "verify-temporal-v1",
  "base_report": {"schema_version": "verify-v1"},
  "temporal_assessments": [{
    "target": {"as_of_date": "2026-11-29", "claim_id": "C1", "citation_id": "R1"},
    "metadata_comparison": "UNKNOWN",
    "diagnostics": ["EFFECTIVE_FROM_UNKNOWN", "EFFECTIVE_TO_NOT_CONFIRMED", "SOURCE_SNAPSHOT_ID_UNKNOWN"],
    "temporal_validity": {"outcome": "UNKNOWN", "reason_codes": ["TEMPORAL_TRUSTED_EVIDENCE_MISSING"], "proof_ids": []},
    "proof": null
  }]
}
```

## Policy và trust boundary

Lớp metadata: BEFORE, WITHIN_REPORTED_INTERVAL, AFTER, UNKNOWN hoặc CONFLICT.
effective_to inclusive như Search; issued_on không thay effective_from.
Null end không đồng nghĩa vẫn hiệu lực hoặc hết hiệu lực.
Trạng thái báo hiện tại không dùng để phủ định/xác nhận ngày lịch sử. Chỉ so sánh
machine status/date mâu thuẫn khi raw source metadata chỉ rõ effect_status_as_of_date
trùng ngày hỏi; đây vẫn chỉ là metadata, không phải authenticated proof.
Ngày malformed/mâu thuẫn → CONFLICT, không sửa ngày hoặc cho legal PASS.

Lớp temporal_validity:
- Không trusted evidence → UNKNOWN, vẫn trả metadata comparison để audit.
- Snapshot thiếu/mâu thuẫn, timeline chưa bao phủ hoặc metadata conflict → UNKNOWN.
- Proof đúng exact passage, snapshot và binding, còn hạn, timeline đủ đến ngày hỏi:
  trong khoảng proof xác nhận → PASS; ngoài khoảng → FAIL.
- effective_to null trong proof chỉ PASS đến confirmed_through, không suy vô hạn.
- Sai target/request/date/hash/snapshot hoặc proof stale/future → lỗi an toàn.

TemporalTarget pin request_id, draft/carrier hashes, as_of_date, claim/citation/
evidence/document/chunk IDs, content hash và snapshot. Proof chứa target, proof_id,
issuer, source_reference, evidence_sha256, observed_at/expires_at, effective_from/to,
confirmed_through, scope EXACT_CITED_PASSAGE và timeline_complete=true.
Whole-document/partial-amendment assertion không được nhận như proof cho đoạn cụ thể.

Resolver là dependency trusted cục bộ, lookup bounded và không I/O live; phải được
cấu hình ngoài report. Production resolver cần tự xác thực issuer/raw evidence và
timeline ở phía intake. Chỉ tạo dict có proof_id/hash không tạo được trust.
Validator gọi dependency độc lập để dựng lại kết quả; không lấy resolver/proof từ report.
Replay phải dùng cùng evidence snapshot ổn định, không sinh observed_at mới mỗi lần.
Không có global registry/cache mặc định hoặc state proof dùng chung request.

Chưa có authenticated production temporal resolver trong repo. CLI hiện chỉ chạy
metadata mode. Temporal agent từ chối inject resolver fixture vào mode live.
PASS/FAIL đã kiểm tra qua Verify API với trusted fake resolver offline; không tuyên
bố có thể xác nhận văn bản thật chỉ bằng bật flag.

Một report có proof được replay qua check_report phải truyền temporal_resolver
độc lập. Graph/output validators hiện không có trust dependency production cho
proof-bearing report: đường graph chỉ hỗ trợ metadata mode, và từ chối proof tự
khai báo. Không đưa proof-bearing fixture vào graph để lách trust validation.
Nối authenticated resolver vào toàn lifecycle/replay của graph là phần tích hợp
tiếp theo khi đã có nguồn evidence thật; không bỏ validation để chạy tạm.

Temporal PASS không nâng legal_version/source_authority hoặc overall VERIFIED.
legal_version giữ UNKNOWN vì chưa có resolver sửa đổi/thay thế/bãi bỏ đủ phạm vi.
Expanded semantic context không nâng nhãn citation; temporal projection trên cả
hai agent dùng cùng target/policy. Check FAIL là defect theo ngày và hiển thị riêng.

## Cách dùng

Fixture CLI, không key:

```powershell
python -B -m scripts.run_multiround --with-verify --repair-mode --check-temporal
python -B -m scripts.run_multiround --with-verify --repair-mode --expand-verify-context --check-temporal
python -B -m examples.verify_temporal_offline
```

Chạy thật sau này thêm --check-temporal vào lệnh --allow-live --with-verify đang
dùng. Flag chỉ đối chiếu metadata hiện có; không backfill hoặc gọi resolver mới.

Python API:

```python
agent = TemporalVerifyAgent(verifier, mode="fixture", temporal_resolver=trusted_fixture)
report = agent.verify(summary, carrier)
check_report(summary, carrier_dict, report, temporal_resolver=trusted_fixture)
```

Nếu chỉ đối chiếu metadata, bỏ temporal_resolver. Với expanded dùng
TemporalAccumulatedVerifyAgent; entrypoints cũ vẫn dùng agent cũ không đổi.

## Kiểm tra/backfill sau này, chưa thực hiện

1. Read-only query bản ghi source của evidence cụ thể để so với artifact; không in DSN.
2. Đối chiếu thuộc tính trang nguồn đã lưu và lịch sử ingestion/upsert/migrations
   để xác định thiếu upstream, bản ghi cũ hay lỗi parse/write; kiểm tra status_observed_at.
3. Dry-run backfill: báo các fields/records dự kiến đổi và provenance; không ghi.
4. Khi được cho phép riêng, cập nhật có điều kiện, không null-overwrite dữ liệu đã
   xác nhận; giữ lịch sử observation. Snapshot phải gắn bản lưu thực, không bịa từ hash.
5. Nạp timeline/scope điều khoản từ nguồn được xác thực rồi mới viết production
   resolver, nối trust replay xuyên graph. Không suy hiệu lực lịch sử từ trạng thái hiện tại.
6. Legal-version lineage/partial amendments còn thiếu; không tuyên bố hoàn thiện.

## Validation

Tests cover date boundaries, null/open ends, conflicts/status observation,
provenance/binding/freshness, tamper, metadata-only graph/CLI, concurrency,
legacy behavior và minimal TL-17-05 replay. Fixture semantic provider chỉ xác nhận
transport/policy behavior, không chứng minh chất lượng pháp lý hay model live.
Kết quả checks thật được bổ sung sau khi chạy xong.

### Kết quả kiểm tra cuối

Kiểm tra trên bản export từ Git index (HEAD + đúng hunks temporal), không dựa vào
các file hiển thị/Summary chưa commit của người dùng:
- `python -B -m pytest tests -q -p no:cacheprovider`: 1.266 passed, 190,23 giây.
- Sau khi bổ sung 6 cases chống proof tamper, hai request và consistency hai scope:
  `python -B -m pytest tests/graph/test_verify_temporal.py -q -p no:cacheprovider`:
  50 passed, 28,98 giây. Không cộng hai số này thành số cases độc lập.
- Ruff check toàn snapshot pass; format --check cho 7 file Python thay đổi pass;
  staged diff --check pass.
- `python -B -m examples.verify_temporal_offline` chạy thành công trên snapshot:
  metadata-only → UNVERIFIED; trusted fixture in-interval → temporal PASS nhưng
  overall UNVERIFIED; trusted fixture outside → INVALID.
- Fixture CLI thường/expanded và TL-17-05 minimal replay đều nằm trong tests pass.
- Không gọi live/backfill; không chạy static type checker hoặc đánh giá model-quality.

Lượt regression đầu trên working tree đang phát triển có một failure từ fixture
mới chỉ trả một đoạn thay vì hai; đã sửa fixture thành hai native evidence và
kiểm tra lại trên snapshot định commit như trên. Không sửa timing tests baseline.