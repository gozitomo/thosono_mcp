# bot — Discord Bot（Gemini + MCP タスク管理）

Discord で受け取ったメッセージを Gemini に渡し、MCP サーバー（`servers/todo.py`）経由で Firestore のタスクを登録・更新・参照して返信する Bot です。
起動方法と環境変数はルートの [README.md](../README.md) を参照してください。

## 構成

```text
Discord ──(on_message)──→ bot/main.py
                              ↓ run_autonomous_agent()
                          bot/agent.py ──→ Gemini API（tools=[session] で自動 Tool Calling）
                              ↓ stdio
                          servers/todo.py（FastMCP）──→ Firestore
```

| ファイル | 役割 |
|---|---|
| `bot/main.py` | discord.py のエントリーポイント。`ALLOWED_USERS` で送信者を制限し、👀 リアクション → Gemini 呼び出し → 返信 |
| `bot/agent.py` | 時刻（JST）と時間帯モードをプロンプトに付け、MCP サーバーを stdio で起動して Gemini を呼ぶ |
| `servers/todo.py` | FastMCP の MCP サーバー。Firestore のタスク操作ツールを提供 |
| `prompts/motivate.md` | 返信時（`mode="reply"`）のプロンプト |
| `prompts/remind.md` | 定時リマインド時（`mode="remind"`）のプロンプト。**現在は呼び出し元なし**（後述） |

## MCP ツール（`servers/todo.py`）

| ツール | 用途 |
|---|---|
| `add_homework` | 宿題・タスクを `homeworks` に登録（複数まとめて可。期限省略時は今日） |
| `sync_todo` | タスクの状態（未着手 / 進行中 / 完了）や期限を更新（複数まとめて可） |
| `get_todo_list` | タスク一覧を取得。`daily_tasks` のうち今日の曜日のものを当日分の `homeworks` として自動追加する |

旧構成にあった `send_message`（Discord へ直接送信）は廃止。返信は Bot 自身が行う。

## Firestore の構造

データベース ID は `FIRESTORE_DATABASE_ID`（既定 `to-do-list`）。

```text
users/{user_id}/
  homeworks/     # 個別の宿題・タスク（title, amount, due_date, status）
  daily_tasks/   # 曜日ごとの繰り返しタスク（monday〜sunday の bool）
```

## 未実装・TODO

1. **定時リマインド**: `run_autonomous_agent(mode="remind")` と `prompts/remind.md` はあるが、旧 FastAPI の `/run` 廃止後は呼び出し元がない。discord.py の `tasks.loop` などで定期実行する。
2. **`routines` / `projects` のツール**: `prompts/motivate.md` は「やりたいこと(projects)」に触れているが、対応するコレクションとツールが未実装。
3. **他クライアントからの MCP 利用**: `servers/todo.py` を Claude Desktop などの MCP クライアントに登録すれば、Bot 以外からもタスクを操作できる。
