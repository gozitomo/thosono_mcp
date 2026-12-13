"""録音済みフォルダを一括処理する: 文字起こし → 議事録生成。

使い方:
    # 最新の録音フォルダを自動で処理
    python -m minutes.pipeline

    # フォルダを指定して処理
    python -m minutes.pipeline recordings/2026-07-26_1430_打合せ
"""

import argparse
from pathlib import Path

from minutes import config
from minutes.summarize.gemini import summarize_session
from minutes.transcribe.stt import transcribe_session


def _latest_session() -> Path:
    """recordings/ 内で最も新しいセッションフォルダを返す。"""
    dirs = [p for p in config.RECORDINGS_DIR.iterdir() if p.is_dir()]
    if not dirs:
        raise FileNotFoundError(f"{config.RECORDINGS_DIR} に録音フォルダがありません。")
    return max(dirs, key=lambda p: p.stat().st_mtime)


def run(session_dir: Path) -> Path:
    """1セッションを文字起こし→議事録まで通す。生成した minutes.md のパスを返す。"""
    session_dir = Path(session_dir)
    print(f"=== 処理対象: {session_dir} ===")
    transcribe_session(session_dir)
    minutes_path = summarize_session(session_dir)
    print("=== 完了 ===")
    return minutes_path


def main() -> None:
    parser = argparse.ArgumentParser(description="録音→議事録の一括処理")
    parser.add_argument(
        "session_dir",
        nargs="?",
        default=None,
        help="処理する録音フォルダ（省略時は最新を自動選択）",
    )
    parser.add_argument(
        "--diarize",
        action="store_true",
        default=False,
        help="話者分離を実行するかどうか",
    )
    args = parser.parse_args()

    session_dir = Path(args.session_dir) if args.session_dir else _latest_session()
    run(session_dir)


if __name__ == "__main__":
    main()
