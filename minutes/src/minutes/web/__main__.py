"""議事録 Web 画面のサーバーを起動する。

使い方（エディタから切り離したターミナルで）:
    uv run python -m minutes.web
iCloud Drive/議事録/受付 に置いた音声も自動で議事録にする（MINUTES_ICLOUD_DIR で場所を変更、空で無効）。
"""

import argparse

import uvicorn

from minutes import config
from minutes.web.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="議事録 Web 画面のサーバー")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-icloud", action="store_true", help="iCloud 受付フォルダを監視しない")
    args = parser.parse_args()

    inbox_dir = None
    if not args.no_icloud and config.ICLOUD_DIR is not None:
        if config.ICLOUD_DIR.parent.exists():
            inbox_dir = config.ICLOUD_DIR
        else:
            print(f"警告: {config.ICLOUD_DIR.parent} が無いので iCloud 受付フォルダは監視しません。")

    # 127.0.0.1 固定: アプリ側に認証が無いので LAN やインターネットへ直接公開しない
    uvicorn.run(create_app(inbox_dir=inbox_dir), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
