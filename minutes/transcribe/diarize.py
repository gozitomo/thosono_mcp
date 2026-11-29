import gc
import json
from pathlib import Path
import whisperx
import whisperx.diarize

from minutes import config

# 1. 設定
device = "cpu"
batch_size = 4
compute_type = "int8"
model_name = "large-v2"

_diarize_model = None

if config.HF_TOKEN == None:
    raise SystemExit("HF_TOKEN が未設定です。.env に追記してください。")


def _get_diarize_model():
    global _diarize_model
    if _diarize_model is None:
        _diarize_model = whisperx.diarize.DiarizationPipeline(
            token=config.HF_TOKEN, device="cpu"
        )
    return _diarize_model


def _diarize_track(audio_path: Path, num_speakers: int | None = None) -> list[dict]:
    """1トラックを文字起こしし->アラインメント->話者分離し、segmentsを返す。"""
    # 2. 文字起こし
    print("文字起こし中 (M4 CPU)...")
    model = whisperx.load_model(
        model_name, device, compute_type=compute_type, language="ja"
    )
    audio = whisperx.load_audio(audio_path)
    result = model.transcribe(audio, batch_size=batch_size)

    gc.collect()

    # 3. アライメント（位置合わせ）
    print("アライメント中...")
    model_a, metadata = whisperx.load_align_model(language_code="ja", device=device)
    result = whisperx.align(
        result["segments"],
        model_a,
        metadata,
        audio,
        device,
        return_char_alignments=False,
    )

    gc.collect()

    # 4. 話者分離
    print("話者分離中...")
    diarize_model = _get_diarize_model()
    diarize_segments = diarize_model(audio, num_speakers=num_speakers)
    result = whisperx.assign_word_speakers(diarize_segments, result)

    # SPEAKER_XX を speaker_1, speaker_2... に付け替える（登場順）
    labels: dict[str, str] = {}
    segments = []
    for seg in result["segments"]:
        text = seg.get("text", "").strip()
        # テキストが空のセグメントはスキップする
        if not text:
            continue
        raw = seg.get("speaker", "UNKNOWN")
        if raw not in labels:
            labels[raw] = f"speaker_{len(labels) + 1}"
        segments.append(
            {
                "speaker": labels[raw],
                "start": round(seg["start"], 2),
                "end": round(seg["end"], 2),
                "text": text,
            }
        )
    return segments


def diarize_file(audio_path: Path, num_speakers: int | None = None):

    audio_path = Path(audio_path)
    segments = _diarize_track(audio_path, num_speakers)
    out_path = audio_path.parent / "transcript.json"
    out_path.write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完了: {out_path}（{len(segments)}セグメント）")
    return out_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("audio", type=Path, help="音声ファイル（m4aなど）")
    parser.add_argument("--speakers", type=int, default=2, help="参加者数（標準2名）")
    args = parser.parse_args()

    diarize_file(args.audio, args.speakers)
