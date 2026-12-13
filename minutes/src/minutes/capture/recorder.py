"""【会議中】自分のマイクと相手の声（システム音声）を"別々の2トラック"で録音する。

- self.wav   : 自分のマイク入力
- others.wav : システム音声（＝Zoomの相手の声）を BlackHole 経由で取得

Macでシステム音声を録るには仮想オーディオデバイス(BlackHole)が必要。
セットアップ手順は minutes/README.md を参照。

使い方:
    # デバイス一覧を確認
    python -m minutes.capture.recorder --list

    # 録音開始（Ctrl+Cで停止し、指定フォルダに2ファイル保存）
    python -m minutes.capture.recorder --name 打合せ
"""

import argparse
import os
import queue
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path
from time import monotonic

import numpy as np
import sounddevice as sd
import soundfile as sf

from minutes import config


def list_devices() -> None:
    """利用可能なオーディオデバイスを表示する（デバイス名の確認用）。"""
    print(sd.query_devices())


class _TrackWriter:
    """1トラック分の録音をキュー経由でwavに書き出すワーカー。"""

    def __init__(self, path: Path, device, samplerate: int, channels: int):
        self.path = path
        self.device = device
        self.samplerate = samplerate
        self.channels = channels
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stop = threading.Event()
        self._stream: sd.InputStream | None = None
        self._thread: threading.Thread | None = None
        self._last_status: str | None = None
        # 一時停止中は届いた音声を捨てる（2トラックとも同じ区間が抜けるので、ずれない）
        self.paused = threading.Event()
        self._peak = 0.0
        # 録れていないことに気づくための記録（health() で返す）
        self._last_callback = (
            0.0  # 最後に音声が届いた時刻（デバイスが外れると更新されなくなる）
        )
        self._last_sound = 0.0  # 最後に無音（完全な 0）でない音が届いた時刻
        self._status_count = 0  # 取りこぼし（input overflow など）の回数
        self.error: str | None = None  # ファイル書き込みのエラー

    def _callback(self, indata, frames, time, status):  # noqa: ANN001
        now = monotonic()
        self._last_callback = now
        if self._stop.is_set() or self.paused.is_set():
            return
        if status:
            # コールバック内でのstderr出力は停止時のロック競合を避けるため記録のみ行う
            self._last_status = str(status)
            self._status_count += 1
        peak = float(np.abs(indata).max(initial=0.0))
        if peak > 0:
            self._last_sound = now
        self._peak = max(self._peak, peak)
        self._q.put(indata.copy())

    def pause(self) -> None:
        self.paused.set()

    def resume(self) -> None:
        # 一時停止していた間は「無音」と数えない
        self._last_sound = self._last_callback = monotonic()
        self.paused.clear()

    def health(self) -> dict:
        """stalled: 音声が届かなくなってからの秒数 / silent: 完全な無音が続いている秒数。"""
        now = monotonic()
        return {
            "stalled": round(now - self._last_callback, 1),
            "silent": round(now - self._last_sound, 1),
            "dropouts": self._status_count,
            "error": self.error,
        }

    def take_level(self) -> float:
        """前回呼んでから今までの最大音量（0〜1）。画面の音量表示用。"""
        peak, self._peak = self._peak, 0.0
        return min(peak, 1.0)

    def _drain(self) -> None:
        with sf.SoundFile(
            self.path,
            mode="w",
            samplerate=self.samplerate,
            channels=self.channels,
            subtype="PCM_16",
        ) as f:
            while not (self._stop.is_set() and self._q.empty()):
                try:
                    f.write(self._q.get(timeout=0.2))
                except queue.Empty:
                    continue
                except Exception as e:  # noqa: BLE001 - ディスクが一杯など。画面に出して録音は続ける
                    self.error = f"{type(e).__name__}: {e}"

    def start(self) -> None:
        self._last_callback = self._last_sound = monotonic()
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()
        self._stream = sd.InputStream(
            device=self.device,
            samplerate=self.samplerate,
            channels=self.channels,
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> bool:
        """録音を停止してファイルをフラッシュする。ストリームが正常終了したらTrueを返す。"""
        self._stop.set()
        stream_closed = True
        if self._stream is not None:
            stream = self._stream
            self._stream = None

            def _close_stream() -> None:
                # abort が失敗しても close は試す（デバイスが外れた後などに失敗する）
                for step in (stream.abort, stream.close):
                    try:
                        step()
                    except Exception as e:  # noqa: BLE001
                        print(f"[{self.path.name}] {step.__name__} に失敗: {e}", file=sys.stderr)

            # CoreAudio/PortAudioのstop/closeがハングする場合に備えてタイムアウト付きで待機
            close_thread = threading.Thread(target=_close_stream, daemon=True)
            close_thread.start()
            close_thread.join(timeout=2.0)
            stream_closed = not close_thread.is_alive()

        if self._thread is not None:
            self._thread.join(timeout=5.0)
        if self._last_status:
            print(f"[{self.path.name}] {self._last_status}", file=sys.stderr)
        return stream_closed


def refresh_devices() -> None:
    """PortAudio のデバイス一覧を読み直す（サーバー起動後に挿したイヤホンなどを反映する）。"""
    try:
        sd._terminate()
        sd._initialize()
    except Exception as e:  # noqa: BLE001 - 読み直せなくても、起動時の一覧で続ける
        print(f"デバイス一覧を読み直せませんでした（起動時の一覧で続けます）: {e}", file=sys.stderr)


def default_output_name() -> str | None:
    """macOS の今のサウンド出力の名前（録音していないときに呼ぶ。一覧を読み直すため）。"""
    refresh_devices()
    try:
        return sd.query_devices(kind="output")["name"]
    except Exception as e:  # noqa: BLE001
        print(f"出力デバイスを確認できませんでした: {e}", file=sys.stderr)
        return None


def _check_input_device(device) -> None:  # noqa: ANN001
    if device is None:
        return
    try:
        sd.query_devices(device, "input")
    except ValueError:
        raise RuntimeError(
            f"録音デバイス「{device}」が見つかりません。BlackHole のインストールとデバイス名を確認してください（README 参照）。"
        ) from None


class TwoTrackRecorder:
    """self.wav（マイク）と others.wav（システム音声）を同時に録音する。一時停止できる。"""

    def __init__(self, out_dir: Path, mic_device=None, system_device=None):  # noqa: ANN001
        self.out_dir = Path(out_dir)
        self.mic_device = mic_device if mic_device is not None else config.MIC_DEVICE
        self.system_device = (
            system_device if system_device is not None else config.SYSTEM_AUDIO_DEVICE
        )
        self.writers = {
            "self": _TrackWriter(
                self.out_dir / "self.wav",
                self.mic_device,
                config.SAMPLE_RATE,
                config.CHANNELS,
            ),
            "others": _TrackWriter(
                self.out_dir / "others.wav",
                self.system_device,
                config.SAMPLE_RATE,
                config.CHANNELS,
            ),
        }

    def start(self) -> None:
        refresh_devices()
        _check_input_device(self.mic_device)
        _check_input_device(self.system_device)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        started: list[_TrackWriter] = []
        try:
            for w in self.writers.values():
                w.start()
                started.append(w)
        except Exception:
            for w in started:
                w.stop()
            raise

    def pause(self) -> None:
        for w in self.writers.values():
            w.pause()

    def resume(self) -> None:
        for w in self.writers.values():
            w.resume()

    def health(self) -> dict[str, dict]:
        return {name: w.health() for name, w in self.writers.items()}

    def levels(self) -> dict[str, float]:
        return {name: w.take_level() for name, w in self.writers.items()}

    def stop(self) -> bool:
        """停止してファイルを閉じる。全ストリームが正常に閉じたら True。"""
        all_closed = True
        for w in self.writers.values():
            try:
                if not w.stop():
                    all_closed = False
            except Exception as e:  # noqa: BLE001
                print(f"[{w.path.name}] 停止エラー: {e}", file=sys.stderr)
                all_closed = False
        return all_closed


def _install_stop_handlers(stop_event: threading.Event) -> dict[int, object]:
    """SIGINT/SIGTERMを捕捉して停止イベントを立てる。2回目のSIGINTでは即時終了する。"""
    if threading.current_thread() is not threading.main_thread():
        return {}

    previous: dict[int, object] = {}

    def _handle_signal(signum, _frame):  # noqa: ANN001
        if not stop_event.is_set():
            stop_event.set()
            return
        if signum == signal.SIGINT:
            os._exit(130)

    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, _handle_signal)
    return previous


def _restore_handlers(previous: dict[int, object]) -> None:
    for sig, handler in previous.items():
        signal.signal(sig, handler)


def _record(session_name: str | None = None) -> tuple[Path, bool]:
    """2トラック同時録音を開始し、Ctrl+Cで停止して (保存フォルダ, 全ストリーム正常終了) を返す。"""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    folder_name = f"{stamp}_{session_name}" if session_name else stamp
    out_dir = config.RECORDINGS_DIR / folder_name
    out_dir.mkdir(parents=True, exist_ok=True)

    recorder = TwoTrackRecorder(out_dir)

    print(f"録音開始 → {out_dir}")
    print("  self.wav   : マイク")
    print(f"  others.wav : {config.SYSTEM_AUDIO_DEVICE}")
    print("停止するには Ctrl+C を押してください。", flush=True)

    stop_event = threading.Event()
    previous_handlers = _install_stop_handlers(stop_event)
    all_closed = True
    try:
        recorder.start()
        while not stop_event.is_set():
            stop_event.wait(timeout=0.5)
        print("\n停止中...", flush=True)
    except KeyboardInterrupt:
        print("\n停止中...", flush=True)
        stop_event.set()
    finally:
        all_closed = recorder.stop()
        _restore_handlers(previous_handlers)

    print(f"保存しました: {out_dir}", flush=True)
    return out_dir, all_closed


def record(session_name: str | None = None) -> Path:
    """2トラック同時録音を開始し、Ctrl+Cで停止して保存フォルダのパスを返す。"""
    out_dir, _ = _record(session_name)
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="2トラック録音")
    parser.add_argument("--list", action="store_true", help="デバイス一覧を表示")
    parser.add_argument("--name", default=None, help="セッション名（フォルダ名に付与）")
    args = parser.parse_args()

    if args.list:
        list_devices()
        return
    _, all_closed = _record(args.name)
    if not all_closed:
        # PortAudioのcloseがハングした場合、atexit(Pa_Terminate)での永続ハングを回避して終了する
        print(
            "警告: オーディオストリームの終了がタイムアウトしたためプロセスを終了します。",
            file=sys.stderr,
            flush=True,
        )
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


if __name__ == "__main__":
    main()
