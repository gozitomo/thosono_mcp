import os
from datetime import datetime, timedelta
from typing import Optional
from google.cloud import firestore
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from dotenv import load_dotenv

# .env を読み込み
load_dotenv()

# FastMCP サーバーインスタンス
mcp = FastMCP("todo-server")

# Firestore クライアントの遅延初期化
_db = None


def get_db() -> firestore.Client:
    global _db
    if _db is None:
        _db = firestore.Client(
            project=os.getenv("GOOGLE_CLOUD_PROJECT"),
            database=os.getenv("FIRESTORE_DATABASE_ID", "to-do-list"),
        )
    return _db


class HomeworkItem(BaseModel):
    title: str = Field(description="宿題・タスクの内容（例：教科書ワーク）")
    amount: str = Field(
        default="1", description="量（例：3ページ）。指定がない場合は '1'"
    )
    due_date: Optional[str] = Field(
        default=None,
        description="期限（例：2026-11-29）。指定がない場合は今日の日付",
    )


class TaskUpdate(BaseModel):
    doc_id: str = Field(description="タスクのドキュメントID")
    status: str = Field(description="更新後の状態（'未着手', '進行中', '完了'）")
    collection_name: str = Field(
        default="homeworks", description="コレクション名（原則 'homeworks'）"
    )
    due_date: Optional[str] = Field(default=None, description="変更後の期限（任意）")


@mcp.tool()
async def add_homework(
    user_id: str,
    items: Optional[list[HomeworkItem]] = None,
    title: Optional[str] = None,
    amount: str = "1",
    due_date: Optional[str] = None,
) -> str:
    """ユーザーが未来の行動やタスク・宿題について口にした時に使用し、Firestoreに新規登録する。複数まとめて登録可能。"""
    today_str = datetime.now().strftime("%Y-%m-%d")

    target_items: list[HomeworkItem] = []
    if items:
        target_items.extend(items)
    elif title:
        target_items.append(
            HomeworkItem(title=title, amount=amount, due_date=due_date or today_str)
        )

    if not target_items:
        return "登録するタスクが見つかりませんでした。"

    db = get_db()
    batch = db.batch()
    registered_titles = []

    for item in target_items:
        doc_ref = (
            db.collection("users")
            .document(user_id)
            .collection("homeworks")
            .document()
        )
        item_due = item.due_date if item.due_date else today_str
        item_amount = item.amount if item.amount else "1"

        data = {
            "title": item.title,
            "amount": item_amount,
            "due_date": item_due,
            "status": "未着手",
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        batch.set(doc_ref, data)
        registered_titles.append(item.title)

    batch.commit()
    titles_str = "、".join(registered_titles)
    return f"☑️{user_id}の宿題『{titles_str}』を登録したよ！"


@mcp.tool()
async def sync_todo(
    user_id: str,
    updates: Optional[list[TaskUpdate]] = None,
    doc_id: Optional[str] = None,
    status: Optional[str] = None,
    collection_name: str = "homeworks",
    due_date: Optional[str] = None,
) -> str:
    """宿題やタスクの状態（未着手、進行中、完了）を更新する。複数まとめて更新可能。"""
    target_updates: list[TaskUpdate] = []
    if updates:
        target_updates.extend(updates)
    elif doc_id and status:
        target_updates.append(
            TaskUpdate(
                doc_id=doc_id,
                status=status,
                collection_name=collection_name,
                due_date=due_date,
            )
        )

    if not target_updates:
        return "更新対象のタスクが指定されていません。"

    db = get_db()
    batch = db.batch()
    updated_count = 0

    try:
        for up in target_updates:
            col = up.collection_name or "homeworks"
            did = up.doc_id
            new_status = up.status

            if not (col and did and new_status):
                continue

            doc_ref = (
                db.collection("users").document(user_id).collection(col).document(did)
            )
            update_data = {
                "status": new_status,
                "updated_at": firestore.SERVER_TIMESTAMP,
            }
            if up.due_date:
                update_data["due_date"] = up.due_date

            batch.set(doc_ref, update_data, merge=True)
            updated_count += 1

        batch.commit()
        return f"✅ {updated_count}件のタスクを更新したよ！お疲れ様！"
    except Exception as e:
        print(f"ERROR: sync_todo failed: {e}")
        return f"更新に失敗しちゃった。エラー: {e}"


@mcp.tool()
async def get_todo_list(user_id: str) -> str:
    """現在の宿題やタスクの一覧をすべて取得する。定期的な毎日のタスクも今日分として反映される。"""
    today_str = datetime.now().strftime("%Y-%m-%d")
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    db = get_db()
    user_ref = db.collection("users").document(user_id)

    # 今日の homeworks 一覧を取得
    homework_list = (
        user_ref.collection("homeworks").where("due_date", "==", today_str).stream()
    )
    homework_titles = {d.to_dict().get("title") for d in homework_list}

    # daily_tasks から今日の分を homeworks に追加
    batch = db.batch()
    daily_docs = list(user_ref.collection("daily_tasks").stream())
    has_new_tasks = False
    current_weekday = datetime.now().strftime("%A").lower()

    for col in daily_docs:
        task_data = col.to_dict()
        is_scheduled = task_data.get(current_weekday)
        if is_scheduled and task_data.get("title") not in homework_titles:
            doc_ref = (
                db.collection("users")
                .document(user_id)
                .collection("homeworks")
                .document()
            )
            data = {
                "title": task_data.get("title"),
                "amount": task_data.get("amount", "1"),
                "unit": task_data.get("unit", ""),
                "due_date": today_str,
                "status": "未着手",
                "updated_at": firestore.SERVER_TIMESTAMP,
            }
            batch.set(doc_ref, data)
            has_new_tasks = True

    if has_new_tasks:
        batch.commit()

    # 表示用データの取得（昨日以降の期限のもの）
    docs = list(user_ref.collection("homeworks").stream())
    tmp_items = []
    for d in docs:
        data = d.to_dict()
        due = data.get("due_date", "")
        if due and due >= yesterday_str:
            data["id"] = d.id
            tmp_items.append(data)

    tmp_items.sort(key=lambda x: x.get("due_date", ""))

    items = []
    for data in tmp_items:
        items.append(
            f"- ID: {data.get('id')} / 期限: {data.get('due_date')} 内容: {data.get('title')} 量: {data.get('amount')} [{data.get('status', 'なし')}]"
        )

    results_text = "【homeworks】\n" + ("\n".join(items) if items else "なし")
    return results_text


if __name__ == "__main__":
    mcp.run()
