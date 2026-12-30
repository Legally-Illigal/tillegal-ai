# tillegal-ai

AI Service của hệ thống Tillegal: API tư vấn pháp lý (LangGraph), worker crawl VBPL và RAG retrieval trên Supabase.

Tài liệu kiến trúc chi tiết nằm trong [.docs/README.md](./.docs/README.md).

## Yêu cầu

- Python 3.12+ và [uv](https://docs.astral.sh/uv/)
- Docker (tuỳ chọn, để chạy bằng container)
- Supabase project (URL, service-role key, `DATABASE_URL`)
- API key cho model provider (OpenAI / Google / ...) theo `.env.example`

## Cài đặt

```powershell
uv sync --all-groups
Copy-Item .env.example .env
```

Điền các biến bắt buộc trong `.env` (file thật không được commit):

```dotenv
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<server-only-key>
DATABASE_URL=postgresql://postgres:<password>@db.<project-ref>.supabase.co:5432/postgres
```

- `DATABASE_URL` dùng để chạy migration trực tiếp lên PostgreSQL; URL-encode ký tự đặc biệt trong mật khẩu.
- Service-role key bypass Row Level Security — chỉ giữ trên server, không đưa vào FE hay log.
- Các biến cấu hình model, workflow và giới hạn crawl (`VBPL_*`) đều được ghi chú sẵn trong `.env.example`.

## Chạy API (local)

```powershell
make run        # tương đương: uv run python -m src.main
```

- API: `http://127.0.0.1:8000`
- Swagger: `http://127.0.0.1:8000/docs`

## Chạy bằng Docker

```powershell
docker compose -f deployments/compose/docker-compose.yml up -d --build
```

Container đọc secret qua `env_file` từ `.env` (image không bake secret), expose cổng 8000 và có healthcheck tại `/docs`. Cache Hugging Face (model E5 ~470 MB lần đầu chạy) được lưu trong named volume nên không tải lại khi restart.

## Migrations

```powershell
make db-migrate     # uv run python -m src.integrations.database.migrator
```

Áp dụng toàn bộ SQL trong `src/integrations/database/supabase/migrations` theo thứ tự tên file, dùng `DATABASE_URL` (không cần Supabase CLI). Mặc định `SUPABASE_AUTO_MIGRATE=false`; bật `true` nếu muốn API tự chạy migration khi khởi động (không khuyến nghị cho production).

## Worker crawl VBPL

Worker chạy cùng lifespan của API và tự resume job pending sau restart. Chạy độc lập (cùng `.env`):

```powershell
uv run python -m src.workers.worker
```

Kích hoạt crawl theo ngày:

```http
POST /ingestion/vbpl/crawl
Content-Type: application/json

{"crawl_date": "2026-12-30"}
```

Bỏ trống body để lấy ngày hiện tại theo múi giờ `Asia/Ho_Chi_Minh`. API trả `202 Accepted` kèm job ID; theo dõi tại `GET /ingestion/vbpl/jobs/{job_id}` (`PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`). Job trùng ngày sẽ được gộp vào job đang chạy.

## Kiểm thử & định dạng

```powershell
make test    # pytest
make lint    # ruff check
uv run ruff format .
```
