"""Web 画面から操作する Mac の2トラック録音（オンライン会議用）。

開始すると「<日時>_MTG」のセッションを status=recording で作り、self.wav / others.wav を録音する。
停止すると two_track のジョブとして登録し、そのまま議事録化する。

録音中だけ macOS のサウンド出力を「複数出力装置」（BlackHole ＋ スピーカー）に切り替え、
停止時に元の出力へ戻す。切り替えには SwitchAudioSource（brew install switchaudio-osx）を使い、
無ければ手動で切り替えるよう画面に案内する。

録音中は2秒ごとに各トラックの状態を調べ、「録れていない」兆候（デバイスが外れた、マイクの音が
来ない、相手の音が来ない、書き込みエラー）を画面に出し、macOS の通知でも知らせる。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from minutes import config
from minutes.web.store import LocalStore, Session
from minutes.web.worker import KeepAwake, Worker

TRACKS = ["self.wav", "others.wav"]
TRACK_LABELS = {"self": "自分（マイク）", "others": "相手（システム音声）"}

# 「録れていない」とみなすまでの秒数
STALL_SECONDS = 3.0  # 音声がまったく届かない（デバイスが外れた・止まった）
SELF_SILENT_SECONDS = 15.0  # マイクが完全な無音（使用許可が無いと 0 が届く）
OTHERS_SILENT_SECONDS = 60.0  # 相手側が完全な無音（出力の設定ミス。相手が黙っているだけの場合もある）
MONITOR_INTERVAL = 2.0


class Recorder(Protocol):
    def start(self) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def levels(self) -> dict[str, float]: ...
    def health(self) -> dict[str, dict]: ...
    def stop(self) -> bool: ...


RecorderFactory = Callable[[Path], Recorder]
Notifier = Callable[[str], None]


def notify_macos(message: str) -> None:
    """macOS の通知センターに出す（音付き）。失敗しても録音には影響させない。"""
    if sys.platform != "darwin":
        return
    script = f'display notification {_applescript_str(message)} with title "議事録: 録音の警告" sound name "Basso"'
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def _applescript_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def check_health(health: dict[str, dict]) -> dict[str, str]:
    """トラックの状態から警告を作る。キーは通知の重複を避けるための識別子。"""
    alerts: dict[str, str] = {}
    for track, h in health.items():
        label = TRACK_LABELS.get(track, track)
        if h.get("error"):
            alerts[f"{track}:error"] = f"{label}の保存でエラーが起きています: {h['error']}"
        if h["stalled"] >= STALL_SECONDS:
            alerts[f"{track}:stalled"] = (
                f"{label}の録音が止まっています。デバイスが外れた可能性があります。録音を止めて、開始し直してください。"
            )
    if "self:stalled" not in alerts and health.get("self", {}).get("silent", 0) >= SELF_SILENT_SECONDS:
        alerts["self:silent"] = (
            "自分のマイクの音が届いていません。ターミナルにマイクの使用許可があるか"
            "（システム設定 → プライバシーとセキュリティ → マイク）、マイクが正しいか確認してください。"
        )
    if "others:stalled" not in alerts and health.get("others", {}).get("silent", 0) >= OTHERS_SILENT_SECONDS:
        alerts["others:silent"] = (
            "相手の音が1分以上届いていません。macOS の出力が複数出力装置になっているか、"
            "会議アプリのスピーカーが「システムと同じ」になっているか確認してください（相手が黙っているだけなら問題ありません）。"
        )
    return alerts


def _default_recorder(out_dir: Path) -> Recorder:
    from minutes.capture.recorder import TwoTrackRecorder

    return TwoTrackRecorder(out_dir)


class OutputSwitcher:
    """macOS のサウンド出力の確認・切り替え（SwitchAudioSource のラッパー）。"""

    def __init__(self, binary: str = "SwitchAudioSource"):
        self.binary = shutil.which(binary) or shutil.which(binary, path="/opt/homebrew/bin:/usr/local/bin")

    def available(self) -> bool:
        """切り替えられるか（SwitchAudioSource があるか）。"""
        return self.binary is not None

    def _run(self, *args: str) -> str:
        assert self.binary
        return subprocess.run(
            [self.binary, *args], capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()

    def current(self) -> str | None:
        """今の出力。SwitchAudioSource が無ければ PortAudio で調べる（録音中は使わないこと）。"""
        if self.binary is None:
            from minutes.capture.recorder import default_output_name

            return default_output_name()
        return self._run("-c", "-t", "output")

    def devices(self) -> list[str]:
        return [line.strip() for line in self._run("-a", "-t", "output").splitlines() if line.strip()]

    def switch(self, name: str) -> None:
        self._run("-s", name, "-t", "output")


class RecordingError(Exception):
    """画面にそのまま出せる録音操作のエラー。"""


class RecordingController:
    """録音は同時に1件だけ。状態はメモリに持ち、セッション側には status=recording だけを残す。"""

    def __init__(
        self,
        store: LocalStore,
        worker: Worker,
        recorder_factory: RecorderFactory | None = None,
        switcher: OutputSwitcher | None = None,
        output_device: str | None = None,
        notifier: Notifier | None = None,
        monitor_interval: float = MONITOR_INTERVAL,
    ):
        self.store = store
        self.worker = worker
        self.recorder_factory = recorder_factory or _default_recorder
        self.switcher = switcher or OutputSwitcher()
        self.output_device = output_device or config.MULTI_OUTPUT_DEVICE
        self.notifier = notifier or notify_macos
        self.monitor_interval = monitor_interval
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.session: Session | None = None
        self.recorder: Recorder | None = None
        self._keep_awake: KeepAwake | None = None
        self._restore_output: str | None = None
        self._notes: list[str] = []
        self._elapsed = 0.0  # 一時停止までに録音した秒数
        self._resumed_at: float | None = None  # 録音中なら、最後に開始/再開した時刻
        self.alerts: dict[str, str] = {}
        self._watch_output = False  # 録音中に出力が変わっていないか見張るか
        self._monitor_stop = threading.Event()

    # --- 状態 ---
    @property
    def active(self) -> bool:
        return self.session is not None

    @property
    def paused(self) -> bool:
        return self.active and self._resumed_at is None

    def elapsed(self) -> float:
        running = time.monotonic() - self._resumed_at if self._resumed_at is not None else 0.0
        return self._elapsed + running

    def status(self) -> dict:
        if not self.active:
            return {"active": False, "output_device": self.output_device}
        assert self.session and self.recorder
        return {
            "active": True,
            "session_id": self.session.id,
            "title": self.session.title,
            "paused": self.paused,
            "elapsed": round(self.elapsed(), 1),
            "levels": self.recorder.levels(),
            "alerts": list(self.alerts.values()),
            "notes": self._notes,
            "worker_busy": self.worker.current is not None,
            "output_device": self.output_device,
        }

    # --- 操作 ---
    def start(self, title: str) -> dict:
        with self._lock:
            if self.active:
                raise RecordingError("すでに録音中です。")
            # 出力が録音できる状態でなければ、セッションを作る前に断る
            self._notes = []
            self._switch_output()
            session = self.store.create(
                title, source="mac_two_track", mode="two_track", audio=list(TRACKS), status="recording"
            )
            recorder = self.recorder_factory(self.store.workdir(session.id))
            self.session, self.recorder = session, recorder
            self.worker.hold()
            try:
                recorder.start()
            except Exception as e:
                self._restore()
                self.worker.release()
                session.status = "error"
                session.error = f"録音を開始できませんでした: {e}"
                self.store.save(session)
                self._reset()
                raise RecordingError(str(e)) from e
            self._keep_awake = KeepAwake().__enter__()
            self._resumed_at = time.monotonic()
            threading.Thread(
                target=self._monitor, args=(recorder, self._monitor_stop), name="minutes-rec-monitor", daemon=True
            ).start()
        return self.status()

    def pause(self) -> dict:
        with self._lock:
            self._require_active()
            if self._resumed_at is not None:
                assert self.recorder
                self.recorder.pause()
                self.alerts = {}
                self._elapsed += time.monotonic() - self._resumed_at
                self._resumed_at = None
        return self.status()

    def resume(self) -> dict:
        with self._lock:
            self._require_active()
            if self._resumed_at is None:
                assert self.recorder
                self.recorder.resume()
                self._resumed_at = time.monotonic()
        return self.status()

    def stop(self, process: bool = True) -> Session:
        """録音を止める。process=True なら議事録化のジョブに登録する（False は未処理のまま残す）。"""
        with self._lock:
            self._require_active()
            assert self.session and self.recorder
            session = self.session
            self._monitor_stop.set()
            closed = self.recorder.stop()
            self._restore()
            if self._keep_awake:
                self._keep_awake.__exit__(None, None, None)
            seconds = round(self.elapsed(), 1)
            self._reset()
            self.worker.release()

        session.progress["timings"] = {"録音": seconds}
        if not closed:
            print("警告: 録音ストリームの終了がタイムアウトしました。音声の末尾が欠けている可能性があります。")
        if process:
            self.worker.enqueue(session)
        else:
            session.status = "uploaded"
            self.store.save(session)
        return session

    def shutdown(self) -> None:
        """サーバー停止時: 録音中なら保存して止める（議事録化は次回の起動後に画面から）。"""
        if self.active:
            self.stop(process=False)

    def check(self) -> None:
        """録音の状態を調べて警告を更新し、新しい警告は通知する（一時停止中は調べない）。"""
        recorder = self.recorder
        if recorder is None or self.paused:
            return
        alerts = check_health(recorder.health())
        if self._watch_output:
            # Bluetooth イヤホンをつなぐと macOS が出力を勝手に切り替える。すぐに気づけるようにする
            try:
                current = self.switcher.current()
            except (OSError, subprocess.SubprocessError):
                current = None
            if current and current != self.output_device:
                alerts["output:changed"] = (
                    f"macOS のサウンド出力が「{current}」に変わり、相手の声が録れていません。"
                    f"出力を「{self.output_device}」に戻してください。"
                )
        new = [text for key, text in alerts.items() if key not in self.alerts]
        self.alerts = alerts
        for text in new:
            print(f"録音の警告: {text}", file=sys.stderr)
            self.notifier(text)

    def _monitor(self, recorder: Recorder, stop: threading.Event) -> None:
        while not stop.wait(self.monitor_interval):
            if self.recorder is not recorder:
                return
            try:
                self.check()
            except Exception as e:  # noqa: BLE001 - 監視の失敗で録音を止めない
                print(f"録音の監視でエラー: {e}", file=sys.stderr)

    def _require_active(self) -> None:
        if not self.active:
            raise RecordingError("録音していません。")

    # --- 出力の切り替え ---
    def _switch_output(self) -> None:
        """録音中の出力を複数出力装置にする。相手の声が録れないと分かっているときは RecordingError。"""
        target = self.output_device
        self._watch_output = False
        if not self.switcher.available():
            current = self.switcher.current()
            if current is None:
                self._notes.append(
                    f"出力を確認できませんでした。macOS のサウンド出力が「{target}」になっているか確認してください。"
                )
            elif current != target:
                raise RecordingError(
                    f"macOS のサウンド出力が「{current}」になっているため、相手の声が録れません。"
                    f"出力を「{target}」に切り替えてから開始してください"
                    "（brew install switchaudio-osx を入れると自動で切り替えます）。"
                )
            return
        try:
            current = self.switcher.current()
            if current == target:
                self._watch_output = True
                return
            if target not in self.switcher.devices():
                self._notes.append(
                    f"出力装置「{target}」が見つかりません。Audio MIDI設定で作成してください（相手の声が録れません）。"
                )
                return
            self.switcher.switch(target)
            self._restore_output = current
            self._watch_output = True
        except (OSError, subprocess.SubprocessError) as e:
            self._notes.append(f"出力を切り替えられませんでした（{e}）。手動で「{target}」にしてください。")

    def _restore(self) -> None:
        if self._restore_output is None:
            return
        try:
            self.switcher.switch(self._restore_output)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"警告: サウンド出力を「{self._restore_output}」に戻せませんでした: {e}")
        self._restore_output = None
