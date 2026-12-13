"""【会議後】各トラックを faster-whisper で文字起こしし、時刻順に統合する。

1対1前提なので「話者分離」は不要:
  self.wav   の発話 → 話者 "self"
  others.wav の発話 → 話者 "other"
両者を開始時刻(start)でマージすれば、会話順のタイムライン(transcript.json)になる。
"""

import json
from pathlib import Path

from faster_whisper import WhisperModel

from minutes import config

# モデルは重いのでプロセス内でキャッシュする
_model: WhisperModel | None = None


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        _model = WhisperModel(
            config.WHISPER_MODEL,
            device="cpu",
            compute_type=config.WHISPER_COMPUTE_TYPE,
        )
    return _model


def _transcribe_track(wav_path: Path, speaker: str) -> list[dict]:
    """1トラックを文字起こしし、発話セグメントのリストを返す。"""
    segments, _info = _get_model().transcribe(
        str(wav_path),
        language=config.WHISPER_LANGUAGE,
        vad_filter=True,  # 無音を除去して精度と速度を上げる
    )
    return [
        {
            "speaker": speaker,
            "start": round(seg.start, 2),
            "end": round(seg.end, 2),
            "text": seg.text.strip(),
        }
        for seg in segments
        if seg.text.strip()
    ]


def transcribe_session(session_dir: Path) -> Path:
    """session_dir 内の self.wav / others.wav を文字起こしし、transcript.json を書き出す。"""
    session_dir = Path(session_dir)
    tracks = [
        (session_dir / "self.wav", "self"),
        (session_dir / "others.wav", "other"),
    ]

    if not any(wav_path.exists() for wav_path, _ in tracks):
        # 空の transcript.json で既存の結果を上書きしないよう、書き出す前に止める
        raise FileNotFoundError(f"{session_dir} に self.wav / others.wav がありません。")

    segments: list[dict] = []
    for wav_path, speaker in tracks:
        if not wav_path.exists():
            print(f"警告: {wav_path} が見つかりません。スキップします。")
            continue
        print(f"文字起こし中: {wav_path.name} ({speaker}) ...")
        segments.extend(_transcribe_track(wav_path, speaker))

    # 発話開始時刻でマージ＝会話のタイムライン
    segments.sort(key=lambda s: s["start"])

    out_path = session_dir / "transcript.json"
    out_path.write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"文字起こし完了: {out_path}（{len(segments)}セグメント）")
    return out_path


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("使い方: python -m minutes.transcribe.stt <session_dir>")
        raise SystemExit(1)
    transcribe_session(Path(sys.argv[1]))
