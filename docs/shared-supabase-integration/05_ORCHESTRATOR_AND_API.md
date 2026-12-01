# Orchestrator, recovery và API

Giữ graph compiled/main và ConversationService. run_shared_demo.py chỉ là adapter terminal quanh official runtime + script run_multiround, không pipeline thứ hai. Empty history thực tế bypass context; không giả có model Context call.

Observed case2: Judge INSUFFICIENT → Refine → Search round2 → Judge → Summary limited → Verify → recovery_stop. Case1 Judge sufficient, Refine không chạy. Recovery wiring/budgets SearchMore/Revision/Retry/Stop được giữ và full offline tests pass; live chỉ chứng minh STOP, không tuyên bố mọi nhánh recovery đều chạy live.

API citation validityStatus không hard-code: citation_validity đọc temporal assessments có proof bound; SUPPORTED hay overall UNVERIFIED không map active/expired. Thêm reportedValidity riêng, backward-compatible fields giữ nguyên, DTO tests cập nhật cho additive field. api_projection.json của2 run thành công được validate bằng ConsultationResponse từ output thật: đây là projection, KHÔNG phải thêm lần gọi HTTP live. API routes/auth/error envelopes được regression-test offline. Không khởi động ingestion worker/migration khi demo CLI.
