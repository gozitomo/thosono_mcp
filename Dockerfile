FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app

# 依存関係を先にインストール（キャッシュ効率UP）
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .

# Discord Bot を起動
CMD ["uv", "run", "python", "-m", "bot.main"]
