"""【会議後】話者ラベル付きの文字起こしを Gemini に渡して議事録(minutes.md)を生成する。

会議フォルダ（recordings/<会議>/）に speakers.json があれば、話者ラベル
（"speaker_1" や "self"/"other"）を実名に置き換えてから渡すので、議事録には実際の発言者名が載る。
対応が書かれていないラベルはそのまま使う。
"""

import json
import os
from pathlib import Path

from google import genai
from google.genai import types

from minutes import config

_PROMPT = """あなたは優秀な議事録作成者です。
以下は複数人の会議の文字起こしです。時刻順に「発言者: 発言内容」で並んでいます。
発言者名は話者分離の結果なので、同じ人が別の名前に分かれたり、別の人が混ざったりすることがあります。
文脈から明らかな場合だけ補正し、確証がなければそのまま使ってください。

参加者（正しい表記）: {participants}

次の構成のMarkdownで、**誰が何を言ったかが分かる**議事録にまとめてください。

# 議事録
- **参加者**
- ## 要約（3〜5行）
- ## 決定事項（各項目に「提案: 誰」「賛成/懸念: 誰」を添える。無ければ「特になし」）
- ## ToDo（担当者と期限。無ければ「特になし」）
- ## 議論の流れ（トピックごとに、発言者名つきで意見を書く。例: 「山田: ○○を提案」「佐藤: △△を懸念」）
- ## 発言者別の主な意見（発言者ごとに2〜3行）

注意:
- 文字起こしの誤変換は文脈から補正してよい。人名は参加者の表記に合わせる。
- 事実を創作しない。曖昧な点は「（要確認）」と付す。

--- 文字起こし ---
{conversation}
"""


def _load_speaker_map(session_dir: Path) -> dict[str, str]:
    """会議フォルダの speakers.json（話者ラベル→表示名）を読む。無ければ空（ラベルをそのまま使う）。"""
    path = session_dir / "speakers.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _speaker_name(seg: dict, speaker_map: dict[str, str]) -> str:
    return speaker_map.get(seg["speaker"], seg["speaker"])


def _participants(segments: list[dict], speaker_map: dict[str, str]) -> list[str]:
    """文字起こしに登場する発言者名を登場順・重複なしで返す。"""
    return list(dict.fromkeys(_speaker_name(seg, speaker_map) for seg in segments))


def _format_conversation(segments: list[dict], speaker_map: dict[str, str]) -> str:
    return "\n".join(f"{_speaker_name(seg, speaker_map)}: {seg['text']}" for seg in segments)


def summarize_session(session_dir: Path) -> Path:
    """session_dir の transcript.json から議事録を生成し minutes.md に書き出す。"""
    session_dir = Path(session_dir)
    transcript_path = session_dir / "transcript.json"
    if not transcript_path.exists():
        raise FileNotFoundError(
            f"{transcript_path} がありません。先に文字起こしを実行してください。"
        )

    segments = json.loads(transcript_path.read_text(encoding="utf-8"))
    speaker_map = _load_speaker_map(session_dir)
    participants = "、".join(_participants(segments, speaker_map))
    conversation = _format_conversation(segments, speaker_map)

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    response = client.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=[
            types.Content(
                role="user",
                parts=[
                    types.Part(
                        text=_PROMPT.format(
                            participants=participants, conversation=conversation
                        )
                    )
                ],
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
