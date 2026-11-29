# thosono_mcp

Discord Bot と Gemini 3.8 Flash、および MCP（Model Context Protocol）による自律型タスク管理システム。

## 概要

- **Bot**: `discord.py` による常駐 Discord Bot
- **LLM**: Gemini 3.8 Flash (`google-genai` SDK / Automatic Function Calling)
- **MCP Server**: FastMCP による Firestore TODO 管理サーバー (`servers/todo.py`)

## 起動方法

### ローカルでの起動
```bash
# 依存関係のインストール
uv sync

# Bot の起動（MCP サーバーは内部で自動起動されます）
uv run python -m bot.main
```

### 必要な環境変数（`.env`）
```env
DISCORD_BOT_TOKEN="your_discord_bot_token"
GEMINI_API_KEY="your_gemini_api_key"
GOOGLE_CLOUD_PROJECT="your_gcp_project_id"
FIRESTORE_DATABASE_ID="to-do-list"
ALLOWED_USERS="tatsuzine_43909"
DISCORD_CHANNEL_ID="your_channel_id"
```
