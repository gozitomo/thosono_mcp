"""iCloud 受付フォルダ監視のテスト。iCloud の代わりに一時フォルダを使う。"""

import os
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from minutes.web import inbox as inbox_mod
from minutes.web.app import create_app
from minutes.web.inbox import parse_name
from test_web import FakeRunner


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("定例_5人", ("定例", 5)),
        ("定例 12人", ("定例", 12)),
        ("新規録音", ("新規録音", None)),
        ("3人", ("無題", 3)),
        ("2026年 第3回", ("2026年 第3回", None)),
    ],
)
def test_parse_name(stem, expected):
    assert parse_name(stem) == expected


@pytest.fixture
def env(tmp_path):
    root, icloud = tmp_path / "recordings", tmp_path / "icloud"
    runner = FakeRunner()
    app = create_app(root=root, runner=runner, inbox_dir=icloud)
    with TestClient(app) as client:
        watcher = app.state.inbox
        watcher.stop()  # テストでは自動走査を止め、scan() を直接呼ぶ
        yield client, watcher, runner, icloud


def drop(icloud, name, data=b"voice memo", mtime=None):
    path = icloud / "受付" / name
    path.write_bytes(data)
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


def test_ingests_after_file_is_stable_and_writes_minutes_back(env):
    client, watcher, runner, icloud = env
    recorded = datetime(2026, 12, 10, 14, 30).timestamp()
    path = drop(icloud, "定例_4人.m4a", mtime=recorded)

    assert watcher.scan() == []  # 1回目はサイズ確認だけ（同期途中かもしれない）
    [session] = watcher.scan()
    assert not path.exists()  # 受付からは移動済み

    assert session.id == "2026-12-10_1430_MTG"
    assert session.title == "定例"
    assert session.source == "icloud"
    assert session.speakers_hint["num"] == 4

    assert client.app.state.worker.wait_idle()
    assert runner.calls[0]["num_speakers"] == 4
    out = icloud / "完了" / "2026-12-10_1430_定例.md"
    assert out.read_text(encoding="utf-8").startswith("# 議事録")


def test_file_still_syncing_is_not_ingested(env):
    _, watcher, _, icloud = env
    path = drop(icloud, "会議.m4a", b"abc")
    watcher.scan()
    path.write_bytes(b"abcdef")  # サイズが変わった＝まだ同期中
    assert watcher.scan() == []
    assert watcher.scan() != []


def test_ignores_non_audio_and_hidden_files(env):
    _, watcher, _, icloud = env
    drop(icloud, "メモ.txt")
    drop(icloud, ".DS_Store")
    drop(icloud, "空.m4a", b"")
    watcher.scan()
    assert watcher.scan() == []


def test_placeholder_requests_download_once(env, monkeypatch):
    _, watcher, _, icloud = env
    calls = []
    monkeypatch.setattr(inbox_mod.subprocess, "run", lambda args, **kw: calls.append(args))
    (icloud / "受付" / ".会議.m4a.icloud").write_bytes(b"")
    watcher.scan()
    watcher.scan()
    assert calls == [["brctl", "download", str(icloud / "受付" / "会議.m4a")]]


def test_error_is_written_back_and_cleared_on_success(env):
    client, watcher, runner, icloud = env
    runner.fail = True
    drop(icloud, "企画.m4a", mtime=datetime(2026, 12, 11, 9, 0).timestamp())
    watcher.scan()
    [session] = watcher.scan()
    assert client.app.state.worker.wait_idle()
    err = icloud / "完了" / "2026-12-11_0900_企画_エラー.txt"
    assert "話者分離に失敗" in err.read_text(encoding="utf-8")

    runner.fail = False
    client.post(f"/api/sessions/{session.id}/retry")
    assert client.app.state.worker.wait_idle()
    assert not err.exists()
    assert (icloud / "完了" / "2026-12-11_0900_企画.md").exists()


def test_web_uploads_are_not_written_to_icloud(env):
    client, _, _, icloud = env
    import io

    client.post("/api/sessions", files={"file": ("a.m4a", io.BytesIO(b"x"), "audio/mp4")})
    assert client.app.state.worker.wait_idle()
    assert list((icloud / "完了").iterdir()) == []
