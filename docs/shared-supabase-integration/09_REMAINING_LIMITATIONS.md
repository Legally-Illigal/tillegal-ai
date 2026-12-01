# Giới hạn còn lại / cần lead review

- Không có trusted temporal resolver đủ provenance để xác nhận độc lập hiệu lực/version/thẩm quyền của passage. Reported metadata assessment đã có, không đồng nghĩa legal VERIFIED. Cần ingestion/schema contract về immutable snapshots, observed_at, source authority và amendment/repeal lineage; migration đề xuất provenance không deploy trong lần này.
- Current BM25 candidate cap trước eligibility vẫn có nguy cơ mất recall. Đã version/review/pin và warning; đề xuất SQL sửa chỉ lưu để lead review, không thay shared RPC. Cần isolated PostgreSQL deployment/plan benchmark trước khi áp dụng correction.
- Case3 chưa hoàn tất vì Judge input >8000 tokens. Chưa có thay đổi cắt evidence, tự tăng context hoặc retry để ép thành công. Demo nên dùng case1 hoặc replaycase2, không hứa live status-QA hoàn chỉnh.
- HTTP35/retrieval50/Search55 không bảo đảm mọi truy vấn dưới deadline; đa subquery/round chia chung workflow240s. Không xác định được nguyên nhân sâu latency từ aggregate stats; không chỉnh index/ranking bừa.
- Query exact dùng authority identity chặt chẽ; “của Hà Nội” không tự coi là “HĐND Thành phố Hà Nội”. Câu demo dùng đúng tên đã xác nhận từ source.
- Hai run full live thành công không chứng minh HTTP API E2E hoặc mọi nhánh recovery live. API contracts/recovery được test offline; projections ghi nhãn rõ.
- Không có DB snapshot lịch sử để tái dựng mọi thay đổi từ database cá nhân sang shared. Không nói mọi lỗi cũ là do DB.
- Chưa commit/push/merge. Old workspaces không sửa. Lead phải review code/migration trước deploy.


## Cập nhật final acceptance

Judge application budget đã sửa10240 sau đo saved request8203 tokens; không còn là giới hạn provider8000. API reportedValidity đã sửa đường truyền từ bound temporal metadata. Ba rechecks mới chưa đạt full live hiệu lực (Query invalid citation, rồi provider503). Ledger hiện16/20; không tự gọi lại/reset khi provider liên tiếp503. Xem11_FINAL_ACCEPTANCE.md; các kết quả12/20 và Case3 token-limit ở trên là lịch sử, không phải trạng thái cuối.
