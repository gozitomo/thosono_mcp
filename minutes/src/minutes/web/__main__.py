"""議事録 Web 画面のサーバーを起動する。

使い方（エディタから切り離したターミナルで）:
    uv run python -m minutes.web
iPhone から使うときは別途 `tailscale serve --bg 8765`（HTTPS で tailnet にだけ公開）。
"""

import argparse

import uvicorn

from minutes.web.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="議事録 Web 画面のサーバー")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    # 127.0.0.1 固定: アプリ側に認証が無いので LAN やインターネットへ直接公開しない
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
