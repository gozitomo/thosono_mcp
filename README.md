# thosono_mcp

Discord Bot（Gemini + MCP による自律型タスク管理）と、会議音声の文字起こし・話者分離・議事録生成パイプライン（`minutes/`）をまとめたモノレポです。

## 構成

- **`bot/`**: `discord.py` + `google-genai`（Gemini 3.8 Flash / Automatic Function Calling）による常駐 Discord Bot（構成・ツール・TODO は [bot/README.md](bot/README.md) を参照）
- **`servers/todo.py`**: FastMCP による Google Cloud Firestore TODO 管理サーバー（Bot から stdio で自動起動）
- **`prompts/`**: Bot 用のプロンプトテンプレート（`motivate.md`, `remind.md`）
- **`minutes/`**: 録音・文字起こし・話者分離・Gemini 議事録生成パイプライン（詳細は [minutes/README.md](minutes/README.md) を参照）

## セットアップ & 起動方法

### 1. 依存関係のインストール

```bash
# Bot / MCP サーバーのみ使う場合
uv sync

# 議事録機能（minutes/）も使う場合
uv sync --all-packages
```

### 2. Discord Bot の起動

```bash
# MCP サーバー（servers/todo.py）は Bot 起動後に内部で自動起動されます
uv run python -m bot.main
```

### 3. 議事録パイプラインの実行

1対1の2トラック録音〜議事録化、および `.m4a` 等の複数人音声の話者分離〜議事録化に対応しています。
詳しいセットアップやコマンドは [minutes/README.md](minutes/README.md) を参照してください。

## 環境変数（`.env` またはシェル環境変数）

### Discord Bot / MCP サーバー用
```env
DISCORD_BOT_TOKEN="your_discord_bot_token"
GEMINI_API_KEY="your_gemini_api_key"
GEMINI_MODEL="gemini-3.8-flash"        # 任意（既定: gemini-3.8-flash）
GOOGLE_CLOUD_PROJECT="your_gcp_project_id"
FIRESTORE_DATABASE_ID="to-do-list"
ALLOWED_USERS="tatsuzine_43909"
DISCORD_CHANNEL_ID="your_channel_id"
```

### 議事録パイプライン（`minutes/`）用
```env
HF_TOKEN="your_huggingface_token"               # 複数人の話者分離（diarize.py）で必須
MINUTES_SYSTEM_AUDIO_DEVICE="BlackHole 2ch"     # 任意（既定: BlackHole 2ch）
MINUTES_GEMINI_MODEL="gemini-3.8-flash"         # 任意（既定: gemini-3.8-flash）
```

> **セキュリティのヒント**: `GEMINI_API_KEY` を `.env` に平文で置きたくない場合は、macOS キーチェーンに保存して起動時のみ環境変数へ渡す運用も利用できます（[minutes/README.md](minutes/README.md) 参照）。
