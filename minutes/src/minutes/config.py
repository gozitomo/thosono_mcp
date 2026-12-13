"""議事録パイプラインの設定を一元管理する。

音声デバイス名は環境によって変わるので、`.env` か環境変数で上書きできるようにする。
デバイスの正確な名前は `python -m minutes.capture.recorder --list` で確認する。
"""

import os
from pathlib import Path

# --- パス ---
PACKAGE_DIR = Path(__file__).resolve().parent  # minutes/src/minutes
MINUTES_DIR = PACKAGE_DIR.parents[1]  # minutes/
PROJECT_ROOT = MINUTES_DIR.parent  # リポジトリ直下（.env の置き場所）
RECORDINGS_DIR = MINUTES_DIR / "recordings"


def _load_dotenv() -> None:
    """プロジェクト直下の .env を読み込む（既存の非空な環境変数は上書きしない）。

    このプロジェクトは python-dotenv を使わない方針なので、依存を増やさず
    最小限の自前パーサで KEY=VALUE を読む。ローカル実行で GEMINI_API_KEY 等を
    拾えるようにするのが目的。
    """
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not os.environ.get(key):
            os.environ[key] = value


_load_dotenv()

HF_TOKEN = os.getenv("HF_TOKEN")  # Hugging Face トークン

# --- 録音デバイス ---
# 自分のマイク（Noneなら既定の入力デバイス）
MIC_DEVICE = os.getenv("MINUTES_MIC_DEVICE") or None
# 相手の声＝システム音声を拾う仮想入力デバイス（例: "BlackHole 2ch"）
# BlackHoleを既定出力にすると音が聞こえなくなるので、
# 「マルチ出力装置（BlackHole + スピーカー）」を作って出力に設定するのが定番。
SYSTEM_AUDIO_DEVICE = os.getenv("MINUTES_SYSTEM_AUDIO_DEVICE") or "BlackHole 2ch"
# Web 画面から録音するとき、録音中だけ macOS のサウンド出力をこの装置に切り替える（終了時に元へ戻す）。
# Audio MIDI設定で作った「複数出力装置」の名前。切り替えには SwitchAudioSource（brew install switchaudio-osx）を使う。
MULTI_OUTPUT_DEVICE = os.getenv("MINUTES_MULTI_OUTPUT_DEVICE") or "複数出力装置"

SAMPLE_RATE = 16000  # Whisperは16kHzが標準
CHANNELS = 1

# --- 文字起こし（faster-whisper） ---
# tiny / base / small / medium / large-v3 … 精度と速度のトレードオフ
WHISPER_MODEL = os.getenv("MINUTES_WHISPER_MODEL", "large-v3")
WHISPER_LANGUAGE = os.getenv("MINUTES_WHISPER_LANGUAGE", "ja")
# CPU: "int8" が無難 / Apple Silicon GPUは faster-whisper 未対応なのでCPU前提
WHISPER_COMPUTE_TYPE = os.getenv("MINUTES_WHISPER_COMPUTE_TYPE", "int8")

# --- 話者分離つき文字起こし（whisperx / diarize.py） ---
# 言語と compute_type は上の WHISPER_LANGUAGE / WHISPER_COMPUTE_TYPE を共用する
DIARIZE_WHISPER_MODEL = os.getenv("MINUTES_DIARIZE_WHISPER_MODEL", "large-v2")
DIARIZE_BATCH_SIZE = int(os.getenv("MINUTES_DIARIZE_BATCH_SIZE", "4"))
# 文字起こしは faster-whisper（CTranslate2）が Metal 非対応のため CPU 固定。
# アライメントは CPU、話者分離（pyannote）は MPS（Apple Silicon GPU）が既定。
DIARIZE_ALIGN_DEVICE = os.getenv("MINUTES_DIARIZE_ALIGN_DEVICE", "cpu")
DIARIZE_DEVICE = os.getenv("MINUTES_DIARIZE_DEVICE", "mps")

# --- iCloud 受付フォルダ（Web サーバー起動時に監視） ---
# 受付（<ここ>/受付）に置かれた音声を議事録にし、<ここ>/完了 に書き戻す。
# MINUTES_ICLOUD_DIR を空にすると監視しない。
_icloud = os.getenv("MINUTES_ICLOUD_DIR", "~/Library/Mobile Documents/com~apple~CloudDocs/議事録")
ICLOUD_DIR = Path(_icloud).expanduser() if _icloud else None

# --- Gemini ---
GEMINI_MODEL = os.getenv("MINUTES_GEMINI_MODEL", "gemini-3.8-flash")
# APIキーは google-genai が GEMINI_API_KEY / GOOGLE_API_KEY を自動参照する
