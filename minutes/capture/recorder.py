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
import queue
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

    def _callback(self, indata, frames, time, status):  # noqa: ANN001
        if status:
            print(f"[{self.path.name}] {status}", file=sys.stderr)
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

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
        self._stop.set()
        if self._thread is not None:
            self._thread.join()


def record(session_name: str | None = None) -> Path:
    """2トラック同時録音を開始し、Ctrl+Cで停止して保存フォルダのパスを返す。"""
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
    print("停止するには Ctrl+C を押してください。")
    for w in writers:
        w.start()
    try:
        threading.Event().wait()  # Ctrl+Cまで待機
    except KeyboardInterrupt:
        print("\n停止中...")
    finally:
        for w in writers:
            w.stop()
    print(f"保存しました: {out_dir}")
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="2トラック録音")
    parser.add_argument("--list", action="store_true", help="デバイス一覧を表示")
    parser.add_argument("--name", default=None, help="セッション名（フォルダ名に付与）")
    args = parser.parse_args()

    if args.list:
        list_devices()
        return
    record(args.name)


if __name__ == "__main__":
    main()
