"""iCloud Drive の受付フォルダを監視し、届いた音声を議事録ジョブにする。

    iCloud Drive/議事録/受付/  ← iPhone のボイスメモを「共有 → ファイルに保存」で置く
    iCloud Drive/議事録/完了/  ← 議事録（.md）やエラー内容（_エラー.txt）を書き戻す

Mac はどこからも接続を受けず、iCloud の同期だけでやり取りする。届いた音声は受付から
recordings/<日時_MTG>/ へ移す（iCloud 上には残さない）。

ファイル名に「5人」のように人数を入れると、話者分離の人数として使う（例: 定例_5人.m4a）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import traceback
from datetime import datetime
from pathlib import Path

from minutes.pipeline import AUDIO_SUFFIXES
from minutes.web.store import LocalStore, Session, safe_filename
from minutes.web.worker import Worker

INBOX_NAME = "受付"
OUTBOX_NAME = "完了"
_SPEAKERS_IN_NAME = re.compile(r"[_\s　-]*(\d{1,2})\s*人$")
_ICLOUD_PLACEHOLDER = re.compile(r"^\.(?P<name>.+)\.icloud$")


def parse_name(stem: str) -> tuple[str, int | None]:
    """ファイル名（拡張子なし）からタイトルと人数を取り出す。「定例_5人」→（"定例", 5）。"""
    m = _SPEAKERS_IN_NAME.search(stem)
    if not m:
        return stem.strip() or "無題", None
    title = stem[: m.start()].strip() or "無題"
    return title, int(m.group(1))


class InboxWatcher:
    def __init__(self, base: Path, store: LocalStore, worker: Worker, interval: float = 10.0):
        self.inbox = Path(base) / INBOX_NAME
        self.outbox = Path(base) / OUTBOX_NAME
        self.store = store
        self.worker = worker
        self.interval = interval
        # 前回の走査で見たファイルの（サイズ, 更新時刻）。2回続けて同じなら同期完了とみなす
        self._seen: dict[Path, tuple[int, float]] = {}
        self._download_requested: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- 外から呼ぶ ---
    def start(self) -> None:
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.outbox.mkdir(parents=True, exist_ok=True)
        self.worker.on_finish.append(self.write_result)
        self._thread = threading.Thread(target=self._loop, name="minutes-inbox", daemon=True)
        self._thread.start()
        print(f"受付フォルダを監視しています: {self.inbox}", flush=True)

    def stop(self) -> None:
        self._stop.set()

    def scan(self) -> list[Session]:
        """受付フォルダを1回走査し、取り込んだセッションを返す。"""
        ingested = []
        current: dict[Path, tuple[int, float]] = {}
        for path in sorted(self.inbox.iterdir()):
            if m := _ICLOUD_PLACEHOLDER.match(path.name):
                # まだ Mac にダウンロードされていない（「ストレージを最適化」など）
                self._request_download(path.parent / m["name"])
                continue
            if not path.is_file() or path.name.startswith(".") or path.suffix.lower() not in AUDIO_SUFFIXES:
                continue
            st = path.stat()
            current[path] = (st.st_size, st.st_mtime)
            if st.st_size > 0 and self._seen.get(path) == current[path]:
                try:
                    ingested.append(self._ingest(path, st.st_mtime))
                    current.pop(path)
                except Exception:  # noqa: BLE001 - 1件の失敗で監視を止めない
                    traceback.print_exc()
        self._seen = current
        return ingested

    def write_result(self, session: Session) -> None:
        """iCloud から来たジョブの結果を完了フォルダに書き戻す。"""
        if session.source != "icloud":
            return
        base = f"{session.id[:15]}_{safe_filename(session.title)}"
        md_path = self.outbox / f"{base}.md"
        err_path = self.outbox / f"{base}_エラー.txt"
        if session.status == "done":
            minutes = self.store.read_text(session.id, "minutes.md") or ""
            md_path.write_text(minutes, encoding="utf-8")
            err_path.unlink(missing_ok=True)
        elif session.status == "error":
            err_path.write_text(
                f"議事録の作成に失敗しました。\n\n{session.error}\n\n"
                "Mac の議事録画面（http://127.0.0.1:8765）から再実行できます。\n",
                encoding="utf-8",
            )

    # --- 内部 ---
    def _loop(self) -> None:
        # 間隔ごとに走査する（stop() されたらすぐ抜ける）
        while not self._stop.wait(self.interval):
            try:
                self.scan()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _request_download(self, path: Path) -> None:
        if path.name in self._download_requested:
            return
        self._download_requested.add(path.name)
        try:
            subprocess.run(["brctl", "download", str(path)], check=False, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            traceback.print_exc()

    def _ingest(self, path: Path, mtime: float) -> Session:
        title, num = parse_name(path.stem)
        audio_name = f"audio{path.suffix.lower()}"
        session = self.store.create(
            title,
            created=datetime.fromtimestamp(mtime),
            source="icloud",
            mode="diarize",
            audio=[audio_name],
            speakers_hint={"num": num, "min": None, "max": None},
        )
        shutil.move(str(path), str(self.store.workdir(session.id) / audio_name))
        self._download_requested.discard(path.name)
        print(f"受付: {path.name} → {session.id}", flush=True)
        self.worker.enqueue(session)
        return session
