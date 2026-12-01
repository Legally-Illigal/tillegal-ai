# Timeout hierarchy

OrchestratorSettings mới: connect5s < HTTP read35s < retrieval50s < Search55s < workflow240s mặc định. Các giá trị có env ORCHESTRATOR_<FIELD_UPPERCASE>, validation strict positive/hierarchy. CLI numeric workflow timeout vẫn override, remaining workflow deadline có thể cắt sớm hơn inner deadlines. Một request nhiều subqueries và2 rounds chia chung deadline, không cam kết mọi max-round luôn đủ thời gian.

Exact PG read vẫn connect3s/statement1.5s/lock0.5s; Verify source-resolution tối đa5s với statement còn lại. DB BM25 hiện function statement_timeout30s. App không sửa DB timeout. Gemini Query/Context95s, provider Judge/Summary90s, Verify60s; toàn graph vẫn bounded/cancellable. I/O đã gửi có thể còn xử lý khi await bị hủy.

runtime_profile, query_search_bootstrap, retrieval_bootstrap, bootstrap lifespan và MultiRoundNodes.search dùng cấu hình này. ClientOptions truyền httpx.Timeout, không hard-code read10. RPC error lưu rpc/category/elapsed/status; SQL57014 và HTTP ReadTimeout được phân loại TIMEOUT, API map504; không log raw DB messages/credentials. Không retry tự động thêm.

Before evidence: HTTP10 fail ở candidate RPC; diagnostic25 từng pass21.112s nhưng không ổn định. After: live-case2 Search round1=31.579s (gồm subqueries), round2=4.165s, hoàn tất cả2. Đây là bounded observed latency, không benchmark nhân quả hoặc bảo đảm mọi RPC tương lai dưới35s.
