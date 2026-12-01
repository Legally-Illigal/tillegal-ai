# Final precommit regression

**1,476 passed in 228.00 seconds; zero skips.** Full suite executed from a clean checkout materialized from the intended Git index, without `.env`, `_evidence`, or old workspace data. Credentials removed from the test environment; no LLM calls or database changes.

Ruff lint of the complete checkout: PASS. Ruff format check of all 427 Python files: PASS. Git working-tree and staged diff checks: PASS. Broad Markdown formatting caveat is recorded in `12_PRECOMMIT_PORTABILITY.md`.

The final run supersedes the historical counts below. Local full log is retained with the live evidence and is intentionally not versioned.

## Historical runs

Full offline suite: **1461 passed / 205.19s**; JUnit `_evidence/full-final.xml`. Sau đó chỉ thêm10 regression cases không đổi production logic, focused cuối **23 passed /1.01s** ở final-focused.xml. Không ghi1461+23 như số tests unique.

Full run đầu1425 pass/36 fail; đã giữ log và sửa root causes: cross-backend metadata equality, injected transport compatibility, nested deadlines/defaults, safe error-contract expectations. Không bỏ test hoặc nới legal guard. Các tests đổi expected API field/timeout/error là thay đổi contract có chủ đích, không che lỗi.

Coverage gồm exact Điều/Khoản/Điểm, canonical mapping, binding/citations, temporal reported/historical/conflict/provenance, proof gating, current-advice/status/history eligibility, API projection, recovery/context và preserved multimode retrieval. RPC audit test thực gọi guard offline với legacy/reviewed/drift/definer/volatile variants. SQL isolated test executes deployed/proposed CTE semantics (SQLite adaptation), không có PostgreSQL isolated deployment test do không có server/container tooling.

Ruff check src tests scripts/run_shared_demo.py PASS; format check397 files PASS; git diff --check PASS. Bằng chứng full/focused/lint giữ trong_evidence. Không external service trong unit fixtures, không LLM ngoài ledger live.
