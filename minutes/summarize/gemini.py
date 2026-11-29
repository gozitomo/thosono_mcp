"""【会議後】話者ラベル付きの文字起こしを Gemini に渡して議事録(minutes.md)を生成する。

speakers.json で "self"/"other" を実名やメールに置き換えてから渡すので、
議事録には実際の発言者名が載る。
"""

import json
import os
from pathlib import Path

from google import genai
from google.genai import types

from minutes import config

_PROMPT = """あなたは優秀な議事録作成者です。
以下は1対1のオンライン会議の文字起こしです。時刻順に「発言者: 発言内容」で並んでいます。

これを読みやすい議事録(Markdown)にまとめてください。構成は次の通り:

# 議事録
- **日時 / 参加者**（参加者は文字起こしに登場する発言者名を使う）
- ## 要約（3〜5行）
- ## 決定事項（箇条書き。無ければ「特になし」）
- ## ToDo / アクションアイテム（担当者と期限が分かれば明記。無ければ「特になし」）
- ## 主な論点・議論の流れ（箇条書き）

注意:
- 文字起こしの誤変換は文脈から自然に補正してよい。
- 事実を創作しない。曖昧な点は「（要確認）」と付す。

--- 文字起こし ---
{conversation}
"""


def _load_speaker_map() -> dict:
    """speakers.json（発言者ラベル→表示名の対応表）を読む。無ければ既定値。"""
    if config.SPEAKERS_JSON.exists():
        return json.loads(config.SPEAKERS_JSON.read_text(encoding="utf-8"))
    return {"self": "自分", "other": "相手"}


def _format_conversation(segments: list[dict], speaker_map: dict) -> str:
    lines = []
    for seg in segments:
        name = speaker_map.get(seg["speaker"], seg["speaker"])
        lines.append(f"{name}: {seg['text']}")
    return "\n".join(lines)


def summarize_session(session_dir: Path) -> Path:
    """session_dir の transcript.json から議事録を生成し minutes.md に書き出す。"""
    session_dir = Path(session_dir)
    transcript_path = session_dir / "transcript.json"
    if not transcript_path.exists():
        raise FileNotFoundError(f"{transcript_path} がありません。先に文字起こしを実行してください。")

    segments = json.loads(transcript_path.read_text(encoding="utf-8"))
    speaker_map = _load_speaker_map()
    conversation = _format_conversation(segments, speaker_map)

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    response = client.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=[
            types.Content(
                role="user",
                parts=[types.Part(text=_PROMPT.format(conversation=conversation))],
            )
        ],
    )

    minutes_md = response.text or ""
    out_path = session_dir / "minutes.md"
    out_path.write_text(minutes_md, encoding="utf-8")
    print(f"議事録を生成しました: {out_path}")
    return out_path


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("使い方: python -m minutes.summarize.gemini <session_dir>")
        raise SystemExit(1)
    summarize_session(Path(sys.argv[1]))
