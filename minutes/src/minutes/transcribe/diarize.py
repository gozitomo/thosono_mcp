"""【会議後】録音ファイル（.m4a など）を whisperx で文字起こし＋話者分離し、transcript.json を書き出す。

処理: 文字起こし（faster-whisper）→ アライメント → 話者分離（pyannote）
話者ラベルは登場順に speaker_1, speaker_2, ... へ付け替える。名前への置き換えは
会議フォルダの speakers.json（summarize/gemini.py）で行う。

使い方:
    python -m minutes.transcribe.diarize minutes/recordings/<会議>/meeting.m4a --speakers 7
    python -m minutes.transcribe.diarize <音声> --min-speakers 5 --max-speakers 9
"""

import gc
import json
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import torch
import whisperx
import whisperx.diarize
from huggingface_hub import get_token

from minutes import config

# 文字起こしは faster-whisper（CTranslate2）が Metal 非対応のため CPU 固定
_TRANSCRIBE_DEVICE = "cpu"

_diarize_model = None


def _diarize_device() -> str:
    """話者分離のデバイス。MPS 指定でも使えない環境では CPU に落とす。"""
    if config.DIARIZE_DEVICE == "mps" and not torch.backends.mps.is_available():
        print("警告: MPS が使えないため話者分離を CPU で実行します。", flush=True)
        return "cpu"
    return config.DIARIZE_DEVICE


def _get_diarize_model():
    global _diarize_model
    if _diarize_model is None:
        # .env / 環境変数の HF_TOKEN を優先し、無ければ `hf auth login` で保存したトークンを使う
        token = config.HF_TOKEN or get_token()
        if not token:
            raise RuntimeError("HF_TOKEN が未設定です。.env に追記するか `hf auth login` してください。")
        _diarize_model = whisperx.diarize.DiarizationPipeline(
            token=token, device=_diarize_device()
        )
    return _diarize_model


@contextmanager
def _log_step(label: str, on_step: Callable[[str], None] | None = None):
    """処理ステップの開始・終了時刻と所要時間を出力する。on_step があれば開始時に段階名を渡す。"""
    if on_step is not None:
        on_step(label)
    start_dt = datetime.now()
    start_perf = time.perf_counter()
    print(f"[{start_dt:%Y-%m-%d %H:%M:%S}] {label} 開始", flush=True)
    yield
    elapsed = time.perf_counter() - start_perf
    print(
        f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {label} 終了（所要時間: {elapsed:.1f}秒）",
        flush=True,
    )


def _relabel(segments: list[dict]) -> list[dict]:
    """SPEAKER_XX を登場順に speaker_1, speaker_2... へ付け替え、空のセグメントを除く。"""
    labels: dict[str, str] = {}
    out = []
    for seg in segments:
        text = seg.get("text", "").strip()
        if not text:
            continue
        raw = seg.get("speaker", "UNKNOWN")
        if raw not in labels:
            labels[raw] = f"speaker_{len(labels) + 1}"
        out.append(
            {
                "speaker": labels[raw],
                "start": round(seg["start"], 2),
                "end": round(seg["end"], 2),
                "text": text,
            }
        )
    return out


def _diarize_track(
    audio_path: Path,
    num_speakers: int | None = None,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    on_step: Callable[[str], None] | None = None,
) -> list[dict]:
    """1ファイルを文字起こし → アライメント → 話者分離し、segments を返す。"""
    # HF_TOKEN 未設定などは、時間のかかる文字起こしの前に気づけるよう先に読み込む
    diarize_model = _get_diarize_model()
    language = config.WHISPER_LANGUAGE

    with _log_step(f"文字起こし（{config.DIARIZE_WHISPER_MODEL} / {_TRANSCRIBE_DEVICE}）", on_step):
        model = whisperx.load_model(
            config.DIARIZE_WHISPER_MODEL,
            _TRANSCRIBE_DEVICE,
            compute_type=config.WHISPER_COMPUTE_TYPE,
            language=language,
        )
        audio = whisperx.load_audio(str(audio_path))
        result = model.transcribe(audio, batch_size=config.DIARIZE_BATCH_SIZE)
        del model
    gc.collect()

    with _log_step(f"アライメント（{config.DIARIZE_ALIGN_DEVICE}）", on_step):
        model_a, metadata = whisperx.load_align_model(
            language_code=language, device=config.DIARIZE_ALIGN_DEVICE
        )
        result = whisperx.align(
            result["segments"],
            model_a,
            metadata,
            audio,
            config.DIARIZE_ALIGN_DEVICE,
            return_char_alignments=False,
        )
        del model_a
    gc.collect()

    with _log_step("話者分離", on_step):
        diarize_segments = diarize_model(
            audio,
            num_speakers=num_speakers,
            min_speakers=min_speakers,
            max_speakers=max_speakers,
        )
        result = whisperx.assign_word_speakers(diarize_segments, result)

    return _relabel(result["segments"])


def diarize_file(
    audio_path: Path,
    num_speakers: int | None = None,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    on_step: Callable[[str], None] | None = None,
) -> Path:
    """音声ファイルを処理し、同じフォルダに transcript.json を書き出してそのパスを返す。

    人数は num_speakers（固定）か min/max_speakers（範囲）で指定する。どれも無ければ自動推定。
    """
    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"{audio_path} が見つかりません。")
    if num_speakers is not None and (min_speakers is not None or max_speakers is not None):
        raise ValueError("人数は --speakers か --min-speakers/--max-speakers のどちらかで指定してください。")

    segments = _diarize_track(audio_path, num_speakers, min_speakers, max_speakers, on_step)
    out_path = audio_path.parent / "transcript.json"
    out_path.write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完了: {out_path}（{len(segments)}セグメント）", flush=True)
    return out_path


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="音声ファイルの文字起こし＋話者分離")
    parser.add_argument("audio", type=Path, help="音声ファイル（m4a など）")
    parser.add_argument("--speakers", type=int, default=None, help="参加人数（固定）。省略時は自動推定")
    parser.add_argument("--min-speakers", type=int, default=None, help="参加人数の下限（途中で人数が変わる会議向け）")
    parser.add_argument("--max-speakers", type=int, default=None, help="参加人数の上限")
    args = parser.parse_args()

    diarize_file(args.audio, args.speakers, args.min_speakers, args.max_speakers)


if __name__ == "__main__":
    main()
