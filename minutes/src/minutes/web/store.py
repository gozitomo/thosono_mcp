"""セッション（= ジョブ）と成果物ファイルの保存先。

A（ローカル）では minutes/recordings/<id>/ に音声・成果物と job.json を置く。
将来 B（Firebase）へ移るときは JobStore を Firestore、BlobStore を Cloud Storage の
実装に差し替える。セッションの形（Session.to_dict()）は Firestore のドキュメントに
そのまま入る JSON にしておく。
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Protocol

# 状態: (recording →) uploaded → queued → transcribing → summarizing → done / error
STATUSES = ("recording", "uploaded", "queued", "transcribing", "summarizing", "done", "error")
ACTIVE_STATUSES = ("transcribing", "summarizing")

JOB_FILE = "job.json"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Session:
    id: str
    title: str
    created_at: str
    source: str = "upload"  # upload / browser / icloud / mac_two_track / cli
    mode: str = "diarize"  # diarize / two_track
    audio: list[str] = field(default_factory=list)
    speakers_hint: dict = field(default_factory=lambda: {"num": None, "min": None, "max": None})
    status: str = "uploaded"
    progress: dict = field(default_factory=lambda: {"step": None, "started_at": None, "timings": {}})
    speaker_map: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    updated_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Session:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


class JobStore(Protocol):
    def create(self, title: str, **fields) -> Session: ...
    def get(self, session_id: str) -> Session: ...
    def list(self) -> list[Session]: ...
    def save(self, session: Session) -> None: ...


class BlobStore(Protocol):
    def put(self, session_id: str, name: str, data: BinaryIO) -> None: ...
    def put_text(self, session_id: str, name: str, text: str) -> None: ...
    def read_text(self, session_id: str, name: str) -> str | None: ...
    def exists(self, session_id: str, name: str) -> bool: ...
    def workdir(self, session_id: str) -> Path:
        """ワーカーが pipeline を実行するローカルのフォルダ（B ではダウンロード先）。"""
        ...


class SessionNotFound(KeyError):
    pass


_STAMPED_DIR = re.compile(r"^(?P<stamp>\d{4}-\d{2}-\d{2}_\d{4})(?:_(?P<title>.+))?$")
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_filename(title: str) -> str:
    """フォルダ名に使えるようにタイトルを整える。"""
    cleaned = _UNSAFE.sub("_", title).strip().strip(".")
    return cleaned[:60] or "無題"


class LocalStore:
    """recordings/<id>/ を使う JobStore 兼 BlobStore のローカル実装。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # --- パス ---
    def _dir(self, session_id: str) -> Path:
        path = (self.root / session_id).resolve()
        if path.parent != self.root.resolve() or not path.is_dir():
            raise SessionNotFound(session_id)
        return path

    def _file(self, session_id: str, name: str) -> Path:
        if Path(name).name != name or name in ("", ".", ".."):
            raise ValueError(f"不正なファイル名: {name}")
        return self._dir(session_id) / name

    # --- JobStore ---
    def create(self, title: str, created: datetime | None = None, **fields) -> Session:
        """セッションを作る。フォルダ名は「日時_MTG」（実名などが入りがちなタイトルはフォルダ名に使わず job.json にだけ持つ）。

        created を渡すとその日時（録音日時など）を使う。省略時は現在時刻。
        """
        created = (created or datetime.now()).astimezone()
        base = f"{created:%Y-%m-%d_%H%M}_MTG"
        with self._lock:
            session_id, n = base, 2
            while (self.root / session_id).exists():
                session_id, n = f"{base}-{n}", n + 1
            (self.root / session_id).mkdir()
            session = Session(
                id=session_id,
                title=title,
                created_at=created.isoformat(timespec="seconds"),
                **fields,
            )
            self._write_job(session)
        return session

    def get(self, session_id: str) -> Session:
        path = self._dir(session_id) / JOB_FILE
        if path.exists():
            return Session.from_dict(json.loads(path.read_text(encoding="utf-8")))
        return self._derive(session_id)

    def list(self) -> list[Session]:
        sessions = []
        for path in self.root.iterdir():
            if path.is_dir() and not path.name.startswith(("_", ".")):
                sessions.append(self.get(path.name))
        return sorted(sessions, key=lambda s: s.created_at, reverse=True)

    def save(self, session: Session) -> None:
        session.updated_at = now_iso()
        with self._lock:
            self._write_job(session)

    def _write_job(self, session: Session) -> None:
        path = self._dir(session.id) / JOB_FILE
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _derive(self, session_id: str) -> Session:
        """CLI で作った job.json の無いフォルダを、中身から推定したセッションとして返す（保存はしない）。"""
        d = self._dir(session_id)
        from minutes.pipeline import AUDIO_SUFFIXES, TWO_TRACK_FILES

        two_track = any((d / n).exists() for n in TWO_TRACK_FILES)
        audio = sorted(
            p.name for p in d.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES
        )
        mtime = datetime.fromtimestamp(d.stat().st_mtime).astimezone().isoformat(timespec="seconds")
        # 「2026-12-05_1400_定例」形式ならフォルダ名の日時とタイトルを使う（無ければ更新日時とフォルダ名）
        created_at, title = mtime, session_id
        if m := _STAMPED_DIR.match(session_id):
            created_at = (
                datetime.strptime(m["stamp"], "%Y-%m-%d_%H%M").astimezone().isoformat(timespec="seconds")
            )
            title = m["title"] or session_id
        speakers = d / "speakers.json"
        return Session(
            id=session_id,
            title=title,
            created_at=created_at,
            source="cli",
            mode="two_track" if two_track else "diarize",
            audio=audio,
            status="done" if (d / "minutes.md").exists() else "uploaded",
            speaker_map=json.loads(speakers.read_text(encoding="utf-8")) if speakers.exists() else {},
            updated_at=mtime,
        )

    # --- BlobStore ---
    def put(self, session_id: str, name: str, data: BinaryIO) -> None:
        import shutil

        with self._file(session_id, name).open("wb") as f:
            shutil.copyfileobj(data, f, length=1024 * 1024)

    def put_text(self, session_id: str, name: str, text: str) -> None:
        self._file(session_id, name).write_text(text, encoding="utf-8")

    def read_text(self, session_id: str, name: str) -> str | None:
        path = self._file(session_id, name)
        return path.read_text(encoding="utf-8") if path.exists() else None

    def exists(self, session_id: str, name: str) -> bool:
        return self._file(session_id, name).exists()

    def workdir(self, session_id: str) -> Path:
        return self._dir(session_id)
