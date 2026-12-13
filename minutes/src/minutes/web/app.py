"""議事録 Web 画面の API（A: Mac ローカルサーバー）。

127.0.0.1 でだけ待ち受け、Mac のブラウザから使う（iPhone とは iCloud Drive の受付フォルダでやり取りする）。
アプリ側の認証は無い（Mac にログインできる人＝使える人、という前提）ので、外部に公開しないこと。
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from minutes import config
from minutes.pipeline import AUDIO_SUFFIXES
from minutes.web.inbox import InboxWatcher
from minutes.web.recording import (
    OutputSwitcher,
    RecorderFactory,
    RecordingController,
    RecordingError,
)
from minutes.web.store import ACTIVE_STATUSES, LocalStore, Session, SessionNotFound
from minutes.web.worker import Runner, Worker

STATIC_DIR = Path(__file__).resolve().parent / "static"


class SpeakerMap(BaseModel):
    speaker_map: dict[str, str]


class RecordStart(BaseModel):
    title: str = ""


def create_app(
    root: Path | None = None,
    runner: Runner | None = None,
    inbox_dir: Path | None = None,
    recorder_factory: RecorderFactory | None = None,
    output_switcher: OutputSwitcher | None = None,
) -> FastAPI:
    """inbox_dir を渡すと、その下の「受付」フォルダを監視する（iCloud Drive 連携）。

    recorder_factory / output_switcher はテストで録音デバイスと出力切り替えを差し替えるためのもの。
    """
    store = LocalStore(root or config.RECORDINGS_DIR)
    worker = Worker(store, store, runner)
    inbox = InboxWatcher(inbox_dir, store, worker) if inbox_dir else None
    recording = RecordingController(store, worker, recorder_factory, output_switcher)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        worker.start()
        if inbox:
            inbox.start()
        yield
        if inbox:
            inbox.stop()
        recording.shutdown()

    app = FastAPI(title="minutes", lifespan=lifespan)
    app.state.store = store
    app.state.worker = worker
    app.state.inbox = inbox
    app.state.recording = recording

    def load(session_id: str) -> Session:
        try:
            return store.get(session_id)
        except SessionNotFound:
            raise HTTPException(404, "セッションが見つかりません。") from None

    def ensure_idle(session: Session) -> None:
        if session.status == "recording":
            raise HTTPException(409, "録音中です。録音を止めてから操作してください。")
        if session.status in (*ACTIVE_STATUSES, "queued"):
            raise HTTPException(409, "処理中です。終わってから操作してください。")

    @app.get("/api/sessions")
    def list_sessions() -> list[dict]:
        return [s.to_dict() for s in store.list()]

    @app.post("/api/sessions", status_code=201)
    def create_session(
        file: Annotated[UploadFile, File()],
        title: Annotated[str, Form()] = "",
        speakers: Annotated[int | None, Form()] = None,
        min_speakers: Annotated[int | None, Form()] = None,
        max_speakers: Annotated[int | None, Form()] = None,
        source: Annotated[str, Form()] = "upload",
    ) -> dict:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in AUDIO_SUFFIXES:
            raise HTTPException(400, f"対応していない形式です（{' / '.join(sorted(AUDIO_SUFFIXES))}）。")
        if speakers is not None and (min_speakers is not None or max_speakers is not None):
            raise HTTPException(400, "人数は固定か範囲のどちらかで指定してください。")
        if source not in ("upload", "browser"):
            raise HTTPException(400, "source が不正です。")

        audio_name = f"audio{suffix}"
        session = store.create(
            title.strip() or Path(file.filename or "").stem or "無題",
            source=source,
            mode="diarize",
            audio=[audio_name],
            speakers_hint={"num": speakers, "min": min_speakers, "max": max_speakers},
        )
        store.put(session.id, audio_name, file.file)
        worker.enqueue(session)
        return session.to_dict()

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> dict:
        return load(session_id).to_dict()

    @app.get("/api/sessions/{session_id}/transcript")
    def get_transcript(session_id: str) -> list[dict]:
        load(session_id)
        text = store.read_text(session_id, "transcript.json")
        if text is None:
            raise HTTPException(404, "文字起こしがまだありません。")
        return json.loads(text)

    @app.get("/api/sessions/{session_id}/minutes", response_class=PlainTextResponse)
    def get_minutes(session_id: str) -> str:
        load(session_id)
        text = store.read_text(session_id, "minutes.md")
        if text is None:
            raise HTTPException(404, "議事録がまだありません。")
        return text

    @app.put("/api/sessions/{session_id}/speakers")
    def put_speakers(session_id: str, body: SpeakerMap) -> dict:
        """話者名を保存し、議事録化だけをやり直す（文字起こしは省略される）。"""
        session = load(session_id)
        ensure_idle(session)
        if not store.exists(session_id, "transcript.json"):
            raise HTTPException(409, "文字起こしが終わってから設定してください。")
        speaker_map = {k: v.strip() for k, v in body.speaker_map.items() if v.strip()}
        store.put_text(session_id, "speakers.json", json.dumps(speaker_map, ensure_ascii=False, indent=2))
        session.speaker_map = speaker_map
        worker.enqueue(session)
        return session.to_dict()

    @app.post("/api/sessions/{session_id}/retry")
    def retry(session_id: str, force: bool = False) -> dict:
        """再実行。force=true なら文字起こしからやり直す。"""
        session = load(session_id)
        ensure_idle(session)
        worker.enqueue(session, force=force)
        return session.to_dict()

    # --- Mac の2トラック録音 ---
    def record_op(fn, *args):
        try:
            return fn(*args)
        except RecordingError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/api/record/status")
    def record_status() -> dict:
        return recording.status()

    @app.post("/api/record/start", status_code=201)
    def record_start(body: RecordStart) -> dict:
        return record_op(recording.start, body.title.strip() or "オンライン会議")

    @app.post("/api/record/pause")
    def record_pause() -> dict:
        return record_op(recording.pause)

    @app.post("/api/record/resume")
    def record_resume() -> dict:
        return record_op(recording.resume)

    @app.post("/api/record/stop")
    def record_stop() -> dict:
        """録音を止めて、議事録化のジョブに登録する。"""
        return record_op(recording.stop).to_dict()

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    return app
