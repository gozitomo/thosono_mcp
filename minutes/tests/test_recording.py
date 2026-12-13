"""Web 画面からの2トラック録音のテスト。録音デバイスと出力切り替えは偽物に差し替える。"""

import json

import pytest
from fastapi.testclient import TestClient
from minutes.web.app import create_app
from minutes.web.recording import check_health
from test_web import FakeRunner, upload


class FakeRecorder:
    instances: list["FakeRecorder"] = []

    def __init__(self, out_dir, fail=False):
        self.out_dir = out_dir
        self.fail = fail
        self.events: list[str] = []
        FakeRecorder.instances.append(self)

    def start(self):
        if self.fail:
            raise RuntimeError("録音デバイス「BlackHole 2ch」が見つかりません。")
        self.events.append("start")

    def pause(self):
        self.events.append("pause")

    def resume(self):
        self.events.append("resume")

    def levels(self):
        return {"self": 0.5, "others": 0.1}

    health_value = {"self": {"stalled": 0.1, "silent": 0.0, "dropouts": 0, "error": None},
                    "others": {"stalled": 0.1, "silent": 0.0, "dropouts": 0, "error": None}}

    def health(self):
        return self.health_value

    def stop(self):
        self.events.append("stop")
        for name in ("self.wav", "others.wav"):
            (self.out_dir / name).write_bytes(b"RIFF")
        return True


class FakeSwitcher:
    def __init__(self, available=True, current="MacBook Airのスピーカー", devices=None):
        self._available = available
        self.output = current
        self._devices = devices if devices is not None else ["MacBook Airのスピーカー", "複数出力装置"]
        self.switched: list[str] = []

    def available(self):
        return self._available

    def current(self):
        return self.output

    def devices(self):
        return self._devices

    def switch(self, name):
        self.switched.append(name)
        self.output = name


class TwoTrackRunner(FakeRunner):
    """two_track では target がセッションフォルダになる。"""


@pytest.fixture
def make_client(tmp_path):
    clients = []

    def make(fail=False, switcher=None):
        # 同じフォルダを2つのサーバーで共有すると、互いのワーカーが同じジョブを処理してしまうので分ける
        root = tmp_path / f"root{len(clients)}"
        FakeRecorder.instances.clear()
        runner = TwoTrackRunner()
        switcher = switcher or FakeSwitcher()
        app = create_app(
            root=root,
            runner=runner,
            recorder_factory=lambda d: FakeRecorder(d, fail=fail),
            output_switcher=switcher,
        )
        notified: list[str] = []
        app.state.recording.notifier = notified.append
        app.state.recording.monitor_interval = 3600  # テストでは check() を直接呼ぶ
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        c.app_state = app.state
        c.runner, c.switcher, c.root = runner, switcher, root
        c.notified = notified
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def test_record_start_pause_stop_processes_two_track(make_client):
    c = make_client()
    assert c.get("/api/record/status").json()["active"] is False

    res = c.post("/api/record/start", json={"title": "1on1"})
    assert res.status_code == 201
    st = res.json()
    assert st["active"] and not st["paused"] and st["title"] == "1on1"
    sid = st["session_id"]
    assert sid.endswith("_MTG")
    assert c.get(f"/api/sessions/{sid}").json()["status"] == "recording"
    # 録音中は出力を複数出力装置へ
    assert c.switcher.output == "複数出力装置"

    assert c.post("/api/record/pause").json()["paused"] is True
    assert c.post("/api/record/resume").json()["paused"] is False

    res = c.post("/api/record/stop")
    assert res.status_code == 200
    assert res.json()["mode"] == "two_track"
    assert c.app_state.worker.wait_idle()

    session = c.get(f"/api/sessions/{sid}").json()
    assert session["status"] == "done"
    assert "録音" in session["progress"]["timings"]
    assert c.runner.calls[0]["target"] == c.root / sid
    assert FakeRecorder.instances[0].events == ["start", "pause", "resume", "stop"]
    # 停止後は元の出力に戻る
    assert c.switcher.output == "MacBook Airのスピーカー"
    assert c.get("/api/record/status").json()["active"] is False


def test_cannot_start_twice_or_operate_when_idle(make_client):
    c = make_client()
    assert c.post("/api/record/stop").status_code == 409
    assert c.post("/api/record/pause").status_code == 409
    c.post("/api/record/start", json={})
    res = c.post("/api/record/start", json={})
    assert res.status_code == 409
    sid = c.get("/api/record/status").json()["session_id"]
    assert c.get(f"/api/sessions/{sid}").json()["title"] == "オンライン会議"
    # 録音中のセッションは再実行できない
    assert c.post(f"/api/sessions/{sid}/retry").status_code == 409


def test_jobs_wait_while_recording(make_client):
    c = make_client()
    c.post("/api/record/start", json={"title": "会議"})
    sid = upload(c).json()["id"]
    assert not c.app_state.worker.wait_idle(timeout=0.3)
    assert c.get(f"/api/sessions/{sid}").json()["status"] == "queued"
    c.post("/api/record/stop")
    assert c.app_state.worker.wait_idle()
    assert c.get(f"/api/sessions/{sid}").json()["status"] == "done"


def test_start_failure_marks_error_and_restores_output(make_client):
    c = make_client(fail=True)
    res = c.post("/api/record/start", json={"title": "会議"})
    assert res.status_code == 409
    assert "BlackHole" in res.json()["detail"]
    assert c.get("/api/record/status").json()["active"] is False
    assert c.switcher.output == "MacBook Airのスピーカー"
    sessions = c.get("/api/sessions").json()
    assert sessions[0]["status"] == "error"
    # ジョブの保留も解除されている
    sid = upload(c).json()["id"]
    assert c.app_state.worker.wait_idle()
    assert c.get(f"/api/sessions/{sid}").json()["status"] == "done"


def test_refuses_to_start_when_output_is_wrong_and_cannot_switch(make_client):
    # SwitchAudioSource が無く、出力がイヤホンのまま → 相手の声が録れないので開始しない
    c = make_client(switcher=FakeSwitcher(available=False, current="イヤホン"))
    res = c.post("/api/record/start", json={})
    assert res.status_code == 409
    assert "イヤホン" in res.json()["detail"] and "switchaudio-osx" in res.json()["detail"]
    assert c.get("/api/sessions").json() == []  # セッションも作らない
    assert c.get("/api/record/status").json()["active"] is False

    # 手動で複数出力装置にしてあれば開始できる
    c.switcher.output = "複数出力装置"
    res = c.post("/api/record/start", json={})
    assert res.status_code == 201
    assert res.json()["notes"] == []
    c.post("/api/record/stop")


def test_alert_when_output_changes_during_recording(make_client):
    c = make_client()
    c.post("/api/record/start", json={})
    rec = c.app_state.recording
    rec.check()
    assert c.get("/api/record/status").json()["alerts"] == []
    c.switcher.output = "イヤホン"  # Bluetooth イヤホンをつないで macOS が切り替えた
    rec.check()
    alerts = c.get("/api/record/status").json()["alerts"]
    assert len(alerts) == 1 and "イヤホン" in alerts[0]
    assert len(c.notified) == 1
    c.post("/api/record/stop")


def test_notes_when_output_device_is_missing(make_client):

    c2 = make_client(switcher=FakeSwitcher(devices=["MacBook Airのスピーカー"]))
    notes = c2.post("/api/record/start", json={}).json()["notes"]
    assert any("見つかりません" in n for n in notes)
    assert c2.switcher.switched == []


def test_server_shutdown_saves_recording_without_processing(tmp_path):
    runner = TwoTrackRunner()
    app = create_app(root=tmp_path, runner=runner, recorder_factory=FakeRecorder, output_switcher=FakeSwitcher())
    with TestClient(app) as c:
        sid = c.post("/api/record/start", json={"title": "会議"}).json()["session_id"]
    job = json.loads((tmp_path / sid / "job.json").read_text(encoding="utf-8"))
    assert job["status"] == "uploaded"
    assert (tmp_path / sid / "others.wav").exists()
    assert runner.calls == []


def test_recording_left_over_after_crash_becomes_error(tmp_path):
    app = create_app(root=tmp_path, runner=TwoTrackRunner())
    store = app.state.store
    session = store.create("会議", mode="two_track", status="recording")
    with TestClient(app):
        pass
    assert store.get(session.id).status == "error"
    assert "録音中にサーバーが停止" in store.get(session.id).error


def healthy(**over):
    h = {"stalled": 0.1, "silent": 0.0, "dropouts": 0, "error": None}
    h.update(over)
    return h


def test_check_health_detects_ways_recording_can_silently_fail():
    assert check_health({"self": healthy(), "others": healthy(silent=30)}) == {}
    a = check_health({"self": healthy(stalled=5, silent=20), "others": healthy()})
    assert list(a) == ["self:stalled"]  # 止まっているときは「無音」は重ねて出さない
    a = check_health({"self": healthy(silent=20), "others": healthy(silent=61)})
    assert set(a) == {"self:silent", "others:silent"}
    assert "マイクの使用許可" in a["self:silent"]
    a = check_health({"self": healthy(error="OSError: No space left on device"), "others": healthy()})
    assert "No space left" in a["self:error"]


def test_alerts_are_shown_and_notified_once(make_client):
    c = make_client()
    c.post("/api/record/start", json={"title": "会議"})
    rec = c.app_state.recording
    rec.check()
    assert c.get("/api/record/status").json()["alerts"] == []

    FakeRecorder.instances[0].health_value = {"self": healthy(stalled=10), "others": healthy()}
    rec.check()
    rec.check()
    alerts = c.get("/api/record/status").json()["alerts"]
    assert len(alerts) == 1 and "止まっています" in alerts[0]
    assert len(c.notified) == 1  # 同じ警告は繰り返し通知しない

    # 一時停止中は調べない（警告も消える）
    c.post("/api/record/pause")
    rec.check()
    assert c.get("/api/record/status").json()["alerts"] == []
    c.post("/api/record/stop")
