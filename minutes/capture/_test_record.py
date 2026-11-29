"""動作確認用: 指定秒数だけ2トラックを"同時"録音して、各トラックの音量を表示する。

使い方:
    uv run python -m minutes.capture._test_record 10
"""

import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

from minutes import config


class _Collector:
    """1デバイスからコールバックで音声を集める。"""

    def __init__(self, device):
        self.device = device
        self.chunks: list[np.ndarray] = []
        self.stream = sd.InputStream(
            device=device,
            samplerate=config.SAMPLE_RATE,
            channels=config.CHANNELS,
            callback=self._cb,
        )

    def _cb(self, indata, frames, t, status):  # noqa: ANN001
        self.chunks.append(indata.copy())

    def data(self) -> np.ndarray:
        if not self.chunks:
            return np.zeros((1, config.CHANNELS), dtype="float32")
        return np.concatenate(self.chunks, axis=0)


def _level(audio: np.ndarray) -> tuple[float, float]:
    """RMS（平均音量）とピーク音量を dBFS で返す。"""
    rms = float(np.sqrt(np.mean(audio**2)))
    peak = float(np.max(np.abs(audio)))
    to_db = lambda x: 20 * np.log10(x) if x > 1e-9 else -120.0
    return to_db(rms), to_db(peak)


def main() -> None:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    out_dir = config.RECORDINGS_DIR / "_test"
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"▶ {seconds}秒間、2トラックを同時録音します。")
    print("  この間に『マイクに向かって喋る』＋『YouTube等を再生』してください。")
    print(f"  self   = マイク（{config.MIC_DEVICE or '既定の入力'}）")
    print(f"  others = {config.SYSTEM_AUDIO_DEVICE}")

    mic = _Collector(config.MIC_DEVICE)
    sysaudio = _Collector(config.SYSTEM_AUDIO_DEVICE)

    print("録音中", end="", flush=True)
    with mic.stream, sysaudio.stream:
        for _ in range(seconds):
            time.sleep(1)
            print(".", end="", flush=True)
    print(" 完了")

    self_audio = mic.data()
    others_audio = sysaudio.data()
    sf.write(out_dir / "self.wav", self_audio, config.SAMPLE_RATE, subtype="PCM_16")
    sf.write(out_dir / "others.wav", others_audio, config.SAMPLE_RATE, subtype="PCM_16")

    print("\n--- 音量チェック（-120dB付近＝ほぼ無音） ---")
    for label, audio in (("self  (マイク)", self_audio), ("others(相手役)", others_audio)):
        rms, peak = _level(audio)
        status = "✅ 音あり" if peak > -40 else "⚠️ ほぼ無音"
        print(f"{label}: RMS={rms:6.1f}dB  Peak={peak:6.1f}dB  {status}")
    print(f"\n保存先: {out_dir}")


if __name__ == "__main__":
    main()
