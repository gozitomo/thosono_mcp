"""音声 → 文字起こし → 議事録（minutes.md）を1コマンドで通す。

入力の種類で文字起こしの方式を切り替える:
  - 音声ファイル（.m4a など）       → 話者分離つき（diarize）
  - self.wav / others.wav があるフォルダ → 1対1の2トラック方式（stt）
  - 音声ファイルが1つだけあるフォルダ   → 話者分離つき（diarize）

会議フォルダに transcript.json が既にあれば文字起こしは飛ばして議事録化だけ行う
（話者分離は時間がかかるため）。やり直すときは --force を付ける。

使い方:
    # 最新の録音フォルダを処理
    python -m minutes.pipeline

    # 音声ファイルを指定（同じフォルダに transcript.json と minutes.md ができる）
    python -m minutes.pipeline minutes/recordings/<会議>/meeting.m4a --speakers 7

    # フォルダを指定
    python -m minutes.pipeline minutes/recordings/2026-07-26_1430_打合せ
"""

import argparse
from collections.abc import Callable
from pathlib import Path

from minutes import config

# 進捗の通知先: (status, step) を受け取る。status は "transcribing" / "summarizing"、
# step は段階名（"文字起こし" など。無ければ None）。Web 画面のワーカーが使う。
ProgressCallback = Callable[[str, str | None], None]

TWO_TRACK_FILES = ("self.wav", "others.wav")
AUDIO_SUFFIXES = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".mp4"}


def _latest_session() -> Path:
    """recordings/ 内で最も新しいセッションフォルダを返す。"""
    dirs = [p for p in config.RECORDINGS_DIR.iterdir() if p.is_dir()]
    if not dirs:
        raise FileNotFoundError(f"{config.RECORDINGS_DIR} に録音フォルダがありません。")
    return max(dirs, key=lambda p: p.stat().st_mtime)


def _resolve_input(path: Path) -> tuple[Path, str, Path | None]:
    """入力パスから (会議フォルダ, 方式 "diarize"/"two_track", 音声ファイル) を決める。"""
    if path.is_file():
        return path.parent, "diarize", path
    if not path.is_dir():
        raise FileNotFoundError(f"{path} が見つかりません。")

    if any((path / name).exists() for name in TWO_TRACK_FILES):
        return path, "two_track", None

    audios = sorted(
        p for p in path.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES
    )
    if len(audios) == 1:
        return path, "diarize", audios[0]
    if not audios:
        raise FileNotFoundError(
            f"{path} に音声ファイル（{' / '.join(TWO_TRACK_FILES)} または .m4a など）がありません。"
        )
    names = "、".join(p.name for p in audios)
    raise ValueError(f"{path} に音声ファイルが複数あります（{names}）。ファイルを直接指定してください。")


def run(
    path: Path,
    num_speakers: int | None = None,
    force: bool = False,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """音声ファイルまたは会議フォルダを議事録まで通す。生成した minutes.md のパスを返す。"""

    def notify(status: str, step: str | None = None) -> None:
        if on_progress is not None:
            on_progress(status, step)

    session_dir, mode, audio_path = _resolve_input(Path(path))
    transcript_path = session_dir / "transcript.json"
    print(f"=== 処理対象: {session_dir}（{mode}） ===", flush=True)

    if transcript_path.exists() and not force:
        print(f"{transcript_path} があるので文字起こしを省略します（やり直すなら --force）。")
    elif mode == "diarize":
        # whisperx は重く HF_TOKEN も要るので、使うときだけ読み込む
        from minutes.transcribe.diarize import diarize_file

        notify("transcribing")
        diarize_file(
            audio_path,
            num_speakers,
            min_speakers,
            max_speakers,
            on_step=lambda step: notify("transcribing", step),
        )
    else:
        from minutes.transcribe.stt import transcribe_session

        notify("transcribing", "文字起こし")
        transcribe_session(session_dir)

    from minutes.summarize.gemini import summarize_session

    notify("summarizing", "議事録生成")
    minutes_path = summarize_session(session_dir)
    print("=== 完了 ===")
    return minutes_path


def main() -> None:
    parser = argparse.ArgumentParser(description="音声 → 文字起こし → 議事録の一括処理")
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=None,
        help="音声ファイルまたは録音フォルダ（省略時は最新の録音フォルダ）",
    )
    parser.add_argument(
        "--speakers",
        type=int,
        default=None,
        help="参加人数（話者分離のときのみ。省略時は自動推定）",
    )
    parser.add_argument("--min-speakers", type=int, default=None, help="参加人数の下限（話者分離のときのみ）")
    parser.add_argument("--max-speakers", type=int, default=None, help="参加人数の上限（話者分離のときのみ）")
    parser.add_argument(
        "--force",
        action="store_true",
        help="transcript.json があっても文字起こしをやり直す",
    )
    args = parser.parse_args()

    run(
        args.path or _latest_session(),
        num_speakers=args.speakers,
        force=args.force,
        min_speakers=args.min_speakers,
        max_speakers=args.max_speakers,
    )


if __name__ == "__main__":
    main()
