# Contributing

## Setup

```powershell
uv sync --all-groups
Copy-Item .env.example .env   # điền secret, không commit file thật
```

## Checks trước khi tạo PR

```powershell
make test              # pytest
make lint              # ruff check
uv run ruff format .   # định dạng
```

## Quy ước

- Giữ logic riêng của Tillegal dưới `src/applications` tách khỏi code framework tái sử dụng dưới `src/framework`.
- Tài liệu kỹ thuật nằm trong `.docs/` — cập nhật cùng lúc khi thay đổi hành vi.
- Commit message theo Conventional Commits (`feat:`, `fix:`, `chore:`, ...).
- PR merge vào `main` bằng **squash merge**; đảm bảo pytest + ruff xanh trước khi merge.
- Không commit secret; cấu hình qua `.env` (đã git-ignore).
