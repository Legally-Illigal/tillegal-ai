# DB contract và SQL cho lead review

Read-only recheck: BM25 STABLE/SECURITY INVOKER, service_role có EXECUTE, SHA2566166638d86e2eb48871889791cd4e3597d523d16b74b50250399032df3848b11. Bản đầy đủ ở `_evidence/rpc_review.json`. Current schema/payload audit trước được tái sử dụng.

Thêm migration versioned20261123230000_optimize_bm25_retrieval.sql tái lập đúng current definition và ACL, CREATE OR REPLACE cùng signature; không chạy migration. Guard ở verify_read_repository.py vẫn kiểm volatility/security/hash, chỉ chấp nhận legacy hoặc reviewed definition. Không blanket-trust.

Current SQL có candidate cap trước eligibility: isolated SQL fixture101 candidates chứng minh có thể bỏ sót candidate hợp lệ sau cap100. Test thực thi hai CTE bodies bằng SQLite với dialect adaptation; không giả là PostgreSQL deployment test. Ranking/score algorithm không đổi. Warning BM25_PREFILTER_CANDIDATE_CAP được đưa qua native handoff tới Judge/Summary; status COMPLETE của retrieval không đồng nghĩa đủ evidence pháp lý.

PROPOSED_BM25_ELIGIBILITY_FIRST.sql giữ semantics eligibility-first của repository, chỉ dành lead review, không auto-deploy hay auto-approve. Cần PostgreSQL isolated deployment/plan benchmark riêng trước khi lead thay RPC. Không rebuild index hoặc ghi Supabase.
