"""Web API とワーカーのテスト。重い処理（文字起こし・Gemini）は偽の runner に差し替える。"""

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from minutes.web.app import create_app
from minutes.web.store import LocalStore


class FakeRunner:
    """pipeline.run の代わり。transcript.json / minutes.md を書き、進捗を通知する。"""

    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, target: Path, *, force=False, on_progress=None, **hint):
        self.calls.append({"target": target, "force": force, **hint})
        session_dir = target.parent if target.is_file() else target
        transcript = session_dir / "transcript.json"
        if force or not transcript.exists():
            on_progress("transcribing", "文字起こし")
            on_progress("transcribing", "話者分離")
            if self.fail:
                raise RuntimeError("話者分離に失敗")
            transcript.write_text(
                json.dumps(
                    [
                        {"speaker": "speaker_1", "start": 0, "end": 1, "text": "始めます"},
                        {"speaker": "speaker_2", "start": 1, "end": 2, "text": "はい"},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        on_progress("summarizing", "議事録生成")
        speakers = session_dir / "speakers.json"
        names = json.loads(speakers.read_text(encoding="utf-8")) if speakers.exists() else {}
        (session_dir / "minutes.md").write_text(f"# 議事録\n参加者: {names}", encoding="utf-8")
        return session_dir / "minutes.md"


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def client(tmp_path, runner):
    app = create_app(root=tmp_path, runner=runner)
    with TestClient(app) as c:
        c.worker = app.state.worker
        c.root = tmp_path
        yield c


def upload(client, name="meeting.m4a", **form):
    return client.post(
        "/api/sessions",
        files={"file": (name, io.BytesIO(b"fake audio"), "audio/mp4")},
        data={k: str(v) for k, v in form.items()},
    )


def test_upload_runs_pipeline_to_done(client, runner):
    res = upload(client, title="定例", speakers=3)
    assert res.status_code == 201
    session = res.json()
    assert session["status"] == "queued"
    assert session["id"].endswith("_MTG")
    assert session["title"] == "定例"

    assert client.worker.wait_idle()
    done = client.get(f"/api/sessions/{session['id']}").json()
    assert done["status"] == "done"
    assert set(done["progress"]["timings"]) == {"文字起こし", "話者分離", "議事録生成"}
    assert runner.calls[0]["num_speakers"] == 3
    assert runner.calls[0]["target"].name == "audio.m4a"
    assert (client.root / session["id"] / "audio.m4a").read_bytes() == b"fake audio"

    assert client.get(f"/api/sessions/{session['id']}/transcript").json()[0]["text"] == "始めます"
    assert client.get(f"/api/sessions/{session['id']}/minutes").text.startswith("# 議事録")


def test_speakers_resummarizes_without_retranscribing(client, runner):
    sid = upload(client).json()["id"]
    assert client.worker.wait_idle()

    res = client.put(
        f"/api/sessions/{sid}/speakers",
        json={"speaker_map": {"speaker_1": " 山田 ", "speaker_2": ""}},
    )
    assert res.status_code == 200
    assert client.worker.wait_idle()

    assert json.loads((client.root / sid / "speakers.json").read_text(encoding="utf-8")) == {"speaker_1": "山田"}
    assert "山田" in client.get(f"/api/sessions/{sid}/minutes").text
    assert runner.calls[-1]["force"] is False
    assert client.get(f"/api/sessions/{sid}").json()["speaker_map"] == {"speaker_1": "山田"}


def test_error_then_retry(tmp_path):
    runner = FakeRunner(fail=True)
    app = create_app(root=tmp_path, runner=runner)
    with TestClient(app) as c:
        sid = upload(c).json()["id"]
        assert app.state.worker.wait_idle()
        failed = c.get(f"/api/sessions/{sid}").json()
        assert failed["status"] == "error"
        assert "話者分離に失敗" in failed["error"]

        runner.fail = False
        assert c.post(f"/api/sessions/{sid}/retry", params={"force": True}).status_code == 200
        assert app.state.worker.wait_idle()
        assert c.get(f"/api/sessions/{sid}").json()["status"] == "done"
        assert runner.calls[-1]["force"] is True


def test_validation(client):
    assert upload(client, name="notes.txt").status_code == 400
    assert upload(client, speakers=3, max_speakers=5).status_code == 400
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.get("/api/sessions/..%2F..%2Fetc").status_code == 404


def test_speakers_rejected_while_busy_or_before_transcript(client, tmp_path):
    store: LocalStore = client.app.state.store
    session = store.create("処理中", audio=["audio.m4a"])
    session.status = "transcribing"
    store.save(session)
    res = client.put(f"/api/sessions/{session.id}/speakers", json={"speaker_map": {}})
    assert res.status_code == 409

    idle = store.create("未処理", audio=["audio.m4a"])
    res = client.put(f"/api/sessions/{idle.id}/speakers", json={"speaker_map": {}})
    assert res.status_code == 409


def test_legacy_cli_folders_are_listed(tmp_path):
    legacy = tmp_path / "2026-07-27_2213_テスト会議"
    legacy.mkdir()
    for name in ("self.wav", "others.wav", "transcript.json", "minutes.md"):
        (legacy / name).write_text("x")
    (tmp_path / "_test").mkdir()  # _ で始まるフォルダは一覧に出さない

    app = create_app(root=tmp_path, runner=FakeRunner())
    with TestClient(app) as c:
        sessions = c.get("/api/sessions").json()
    assert [s["id"] for s in sessions] == [legacy.name]
    assert sessions[0]["status"] == "done"
    assert sessions[0]["mode"] == "two_track"
    assert not (legacy / "job.json").exists()  # 推定するだけで書き込まない


def test_restart_marks_interrupted_jobs_as_error(tmp_path):
    store = LocalStore(tmp_path)
    interrupted = store.create("途中", audio=["audio.m4a"])
    interrupted.status = "summarizing"
    store.save(interrupted)

    app = create_app(root=tmp_path, runner=FakeRunner())
    with TestClient(app) as c:
        s = c.get(f"/api/sessions/{interrupted.id}").json()
    assert s["status"] == "error"
    assert "中断" in s["error"]


def test_legacy_folders_sorted_by_name_timestamp(tmp_path):
    # フォルダの更新日時ではなく、名前のタイムスタンプで並ぶ（名前が無いものは更新日時）
    for name in ("2026-07-27_2213_MTG", "2026-12-05_1358_MTG", "2026-09-14_1927"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "minutes.md").write_text("x")
    store = LocalStore(tmp_path)
    sessions = store.list()
    assert [s.id for s in sessions] == ["2026-12-05_1358_MTG", "2026-09-14_1927", "2026-07-27_2213_MTG"]
    assert sessions[0].title == "MTG"
    assert sessions[0].created_at.startswith("2026-12-05T13:58")
    assert sessions[1].title == "2026-09-14_1927"
