import os
from datetime import datetime
from pathlib import Path
import pytz
from google import genai
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dotenv import load_dotenv

# .env を読み込み
load_dotenv()

# プロジェクトルートのパス
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# モデル名（ユーザー指定: 3.8 Flash）
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


def get_gemini_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        # APIキーがない場合は環境変数またはADCから推論
        return genai.Client()
    return genai.Client(api_key=api_key)


async def run_autonomous_agent(
    user_name: str, user_text: str = "", mode: str = "reply"
) -> str:
    """Gemini API と MCP (servers/todo.py) を連携して回答テキストを生成する。"""
    # JSTで時刻を取得
    jst = pytz.timezone("Asia/Tokyo")
    now = datetime.now(jst)
    current_time_str = now.strftime("%Y年%m月%d日 %H時%M分")

    # 時間帯の判定
    hour = now.hour
    if 5 <= hour < 16:
        period = "始動・応援モード"
    elif 16 <= hour < 21:
        period = "集中・進捗確認モード"
    else:
        period = "振り返り・承認モード"

    # MCP サーバーの起動パラメータ（ローカル stdio 接続）
    server_script = str(PROJECT_ROOT / "servers" / "todo.py")
    server_params = StdioServerParameters(
        command="python",
        args=[server_script],
        env=dict(os.environ),
    )

    # プロンプトテンプレートの読み込み
    prompt_file = (
        PROJECT_ROOT / "prompts" / ("motivate.md" if mode == "reply" else "remind.md")
    )
    with open(prompt_file, "r", encoding="utf-8") as f:
        prompt_template = f.read()

    channel_id = os.getenv("DISCORD_CHANNEL_ID", "")
    context_header = f"【現在の時刻: {current_time_str} （{period}）】\n"
    prompt = context_header + prompt_template.replace("{{channel_id}}", channel_id)

    if mode == "reply":
        prompt += f"\n現在、{user_name}さんから「{user_text}」というメッセージが届いています。適切にツールを実行し、回答テキストを返してください。"
    else:
        prompt += f"\n定期リマインドの時間です。まずはツールの get_todo_list を使って、{user_name}さんの現在の状況を確認してから、話しかけてください。"

    prompt += "\n\n【重要】ユーザーへの返答メッセージは、ツールを使わずに通常のテキスト（Markdown形式）として直接出力してください。"

    client = get_gemini_client()
    try:
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                # tools=[session] を渡すだけで、ツール一覧取得・スキーマ変換・実行ループが全自動で行われます
                response = await client.aio.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt,
                    config={"tools": [session]},
                )

                if response.text:
                    return response.text
                return "タスクの処理が完了したよ！"

    except Exception as e:
        print(f"Agent実行エラー: {e}")
        import traceback

        traceback.print_exc()
        return f"ごめんね、エラーが発生しちゃった🌀: {e}"
