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
        self._q: "queue.Queue[np.ndarray]" = queue.Queue()
        self._stop = threading.Event()
        self._stream: sd.InputStream | None = None
        self._thread: threading.Thread | None = None
        self._last_status: str | None = None

    def _callback(self, indata, frames, time, status):  # noqa: ANN001
        if self._stop.is_set():
            return
        if status:
            # コールバック内でのstderr出力は停止時のロック競合を避けるため記録のみ行う
            self._last_status = str(status)
        self._q.put(indata.copy())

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

    def start(self) -> None:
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
                try:
                    stream.abort()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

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

    writers = [
        _TrackWriter(
            out_dir / "self.wav",
            config.MIC_DEVICE,
            config.SAMPLE_RATE,
            config.CHANNELS,
        ),
        _TrackWriter(
            out_dir / "others.wav",
            config.SYSTEM_AUDIO_DEVICE,
            config.SAMPLE_RATE,
            config.CHANNELS,
        ),
    ]

    print(f"録音開始 → {out_dir}")
    print("  self.wav   : マイク")
    print(f"  others.wav : {config.SYSTEM_AUDIO_DEVICE}")
    print("停止するには Ctrl+C を押してください。", flush=True)

    stop_event = threading.Event()
    previous_handlers = _install_stop_handlers(stop_event)
    all_closed = True
    try:
        for w in writers:
            w.start()
        while not stop_event.is_set():
            stop_event.wait(timeout=0.5)
        print("\n停止中...", flush=True)
    except KeyboardInterrupt:
        print("\n停止中...", flush=True)
        stop_event.set()
    finally:
        for w in writers:
            try:
                if not w.stop():
                    all_closed = False
            except Exception as e:
                print(f"[{w.path.name}] 停止エラー: {e}", file=sys.stderr)
                all_closed = False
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
