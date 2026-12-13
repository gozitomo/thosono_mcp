FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app

# 依存関係を先にインストール（キャッシュ効率UP）
COPY pyproject.toml uv.lock ./
# uv workspace のメンバー定義（minutes 本体はイメージに含めない）
COPY minutes/pyproject.toml minutes/README.md ./minutes/
RUN uv sync --frozen --no-dev

COPY . .

# Discord Bot を起動
CMD ["uv", "run", "python", "-m", "bot.main"]
