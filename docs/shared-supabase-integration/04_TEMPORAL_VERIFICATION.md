# Reported metadata và legal validity

Read-only facts vẫn197 sources,0 snapshot IDs,6 fully expired thiếu effective_to,21 partially expired. Không có structured amendment/replacement/repeal lineage hoặc authenticated passage timeline; không tạo TemporalProof/resolver giả. Live trusted temporal resolver vẫn bị guard nếu chưa có provenance hợp lệ; đây là giới hạn dữ liệu được giữ nguyên.

Mở rộng temporal.py: assess_reported_status phân biệt ACTIVE/NOT_YET_EFFECTIVE/EXPIRED/PARTIALLY_EXPIRED/CONFLICT/UNKNOWN. Source status và status_at_requested_date tách riêng; không dùng status hôm nay suy ngược lịch sử khi thiếu observed_on/timeline. Khoảng ngày được báo không trở thành proof; citation_validity chỉ trả active/expired khi có temporal proof bound hợp lệ.

Current source metadata thiếu thời điểm quan sát có provenance nên có thể source_reported_status=ACTIVE nhưng status_at_requested_date=UNKNOWN. Không tự gán ngày cập nhật thành ngày hiệu lực. “50%”, “30 ngày” trong nội dung luật không phải hiệu lực của văn bản.

Search current advice loại nguồn được báo hết hiệu lực toàn bộ; historical lookup, quote lookup và câu hỏi hiệu lực giữ evidence cùng cảnh báo. Test chạy thật Search với fixture xác nhận cả4 đường. Hết hiệu lực một phần không làm mọi khoản bị loại. Metadata/warnings đi qua native carrier và temporal report; không mutate citation binding.

## Thiết kế provenance đề xuất, chưa triển khai

PROPOSED_SOURCE_OBSERVATIONS.sql chỉ thêm observation log đề xuất: source identity, observed_at, source URL, retrieved-content hash và các ngày/trạng thái do nguồn báo cáo. Không backfill/suy ngày cho197 sources, không thêm cột trusted=true hoặc tự tạo TemporalProof.

Trước triển khai cần lead review append-only writer/RLS/grants, immutable snapshots, provenance authentication và signed legal lineage events theo exact passage/locator/version. Production resolver chỉ được trả TemporalProof sau khi xác thực issuer/signature, content hash và snapshot binding, exact-passage scope, timeline completeness và confirmed_through/as_of_date. Observation DB đơn thuần không đủ cho PASS. Không có nguồn/provenance đáng tin như vậy được xác nhận trong lần này, nên giữ trusted resolver live bị chặn.
