import os
import discord
from discord.ext import commands
from dotenv import load_dotenv
from bot.agent import run_autonomous_agent

# .env を読み込み
load_dotenv()

# Discord クライアントの初期化
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# 許可されたユーザーリスト（環境変数 ALLOWED_USERS があればカンマ区切りで取得）
env_users = os.getenv("ALLOWED_USERS")
ALLOWED_USERS = (
    [u.strip() for u in env_users.split(",") if u.strip()]
    if env_users
    else ["tatsuzine_43909"]
)


@bot.event
async def on_ready():
    print(f"🤖 Bot is logged in as {bot.user} (ID: {bot.user.id})")
    print(f"🔒 Allowed users: {ALLOWED_USERS}")


@bot.event
async def on_message(message: discord.Message):
    # Bot 自身のメッセージは無視
    if message.author.bot:
        return

    # ユーザー制限チェック
    if ALLOWED_USERS and message.author.name not in ALLOWED_USERS:
        print(f"DEBUG: 許可されていないユーザーからのアクセス: {message.author.name}")
        return

    print(f"DEBUG: 受信 - {message.author.name}: {message.content}")

    try:
        # 処理中であることを示すリアクション
        await message.add_reaction("👀")

        # 入力中ステータス（typing）を表示しながら Gemini + MCP を実行
        async with message.channel.typing():
            reply_text = await run_autonomous_agent(
                user_name=message.author.name,
                user_text=message.content,
                mode="reply",
            )

        # Discord に返信
        if reply_text:
            await message.reply(reply_text)

    except Exception as e:
        print(f"エラー発生: {e}")
        await message.reply(f"ごめんね、エラーが発生しちゃった🌀: {e}")


def main():
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise ValueError("DISCORD_BOT_TOKEN が環境変数に設定されていません。")
    bot.run(token)


if __name__ == "__main__":
    main()
