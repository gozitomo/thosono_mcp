"""ジョブを1件ずつ取り出して pipeline を実行し、セッションの状態を更新するワーカー。

A ではプロセス内のキュー＋スレッド。B では Firestore の queued ジョブを監視する形に置き換える。
文字起こし・話者分離は重いので並列にせず1件ずつ処理する。
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from minutes.web.store import ACTIVE_STATUSES, BlobStore, JobStore, Session, now_iso

# pipeline.run と同じ引数を受け取る関数（テストでは差し替える）
Runner = Callable[..., Path]


def _default_runner(*args, **kwargs) -> Path:
    from minutes.pipeline import run

    return run(*args, **kwargs)


class KeepAwake:
    """macOS で処理中だけスリープを防ぐ（caffeinate）。"""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    def __enter__(self):
        if sys.platform == "darwin":
            try:
                self._proc = subprocess.Popen(["caffeinate", "-i"])
            except OSError:
                self._proc = None
        return self

    def __exit__(self, *exc):
        if self._proc is not None:
            self._proc.terminate()
            self._proc.wait(timeout=5)


class Worker:
    def __init__(self, jobs: JobStore, blobs: BlobStore, runner: Runner | None = None):
        self.jobs = jobs
        self.blobs = blobs
        self.runner = runner or _default_runner
        self._queue: queue.Queue[tuple[str, bool]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self.current: str | None = None
        # 録音中は新しいジョブを始めない（文字起こしの CPU 負荷で録音が途切れないように）
        self._gate = threading.Event()
        self._gate.set()
        # ジョブが完了またはエラーで終わったときに呼ぶ関数（iCloud への書き戻しなど）
        self.on_finish: list[Callable[[Session], None]] = []

    # --- 外から呼ぶ ---
    def start(self) -> None:
        self._recover()
        self._thread = threading.Thread(target=self._loop, name="minutes-worker", daemon=True)
        self._thread.start()

    def enqueue(self, session: Session, force: bool = False) -> None:
        session.status = "queued"
        session.error = None
        session.progress = {"step": None, "started_at": None, "timings": session.progress.get("timings", {})}
        self.jobs.save(session)
        self._queue.put((session.id, force))

    def hold(self) -> None:
        """新しいジョブを始めないようにする（処理中のジョブはそのまま続く）。"""
        self._gate.clear()

    def release(self) -> None:
        self._gate.set()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """キューが空で処理中でもない状態になるまで待つ（テスト用）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.02)
        return False

    # --- 内部 ---
    def _recover(self) -> None:
        """サーバー再起動時: 処理途中だったものはエラーに、待ち行列にいたものは積み直す。"""
        for session in self.jobs.list():
            if session.status == "recording":
                session.status = "error"
                session.error = (
                    "録音中にサーバーが停止しました。停止までの録音は残っているので、"
                    "「続きから再実行」でそこまでを議事録にできます。"
                )
                self.jobs.save(session)
            elif session.status in ACTIVE_STATUSES:
                session.status = "error"
                session.error = "サーバーの停止で処理が中断されました。再実行してください。"
                self.jobs.save(session)
            elif session.status == "queued":
                self._queue.put((session.id, False))

    def _loop(self) -> None:
        while True:
            session_id, force = self._queue.get()
            self._gate.wait()
            try:
                self._process(session_id, force)
            finally:
                self._queue.task_done()

    def _process(self, session_id: str, force: bool) -> None:
        session = self.jobs.get(session_id)
        self.current = session_id
        step_started = {"step": None, "t": 0.0}

        def on_progress(status: str, step: str | None) -> None:
            # 前の段階の所要時間を記録してから、新しい段階に進める
            now = time.monotonic()
            if step_started["step"] is not None:
                session.progress["timings"][step_started["step"]] = round(now - step_started["t"], 1)
            step_started.update(step=step, t=now)
            session.status = status
            session.progress["step"] = step
            session.progress["started_at"] = now_iso()
            self.jobs.save(session)

        workdir = self.blobs.workdir(session_id)
        target = workdir / session.audio[0] if session.mode == "diarize" and session.audio else workdir
        hint = session.speakers_hint or {}
        if force:
            session.progress["timings"] = {}

        try:
            with KeepAwake():
                self.runner(
                    target,
                    num_speakers=hint.get("num"),
                    force=force,
                    min_speakers=hint.get("min"),
                    max_speakers=hint.get("max"),
                    on_progress=on_progress,
                )
            on_progress("done", None)
        except Exception as e:  # noqa: BLE001 - ジョブの失敗は状態に残して次へ進む
            traceback.print_exc()
            session.status = "error"
            session.error = f"{type(e).__name__}: {e}"
            self.jobs.save(session)
        finally:
            self.current = None

        for callback in self.on_finish:
            try:
                callback(session)
            except Exception:  # noqa: BLE001 - 通知の失敗でワーカーを止めない
                traceback.print_exc()
