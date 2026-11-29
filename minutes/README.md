# minutes — Zoom会議 議事録パイプライン（1対1版）

Zoom会議の音声を「自分」「相手」の2トラックで録音し、会議後に一括で
文字起こし → Gemini で議事録化します。**主催者権限は不要**です（OSレベルで音声を取得するため）。

> ⚠️ 相手の声を録音・文字起こしします。**会議冒頭で「議事録用に文字起こしします」と一言伝える**ことを推奨します。

## 仕組み

```
[会議中]  マイク ─────────────→ self.wav
          Zoomの相手の声（システム音声）
            └ BlackHole 経由 ──→ others.wav

[会議後]  self.wav / others.wav
            → faster-whisper で文字起こし（時刻付き）
            → 時刻順にマージ（self / other ラベル）
            → Gemini で議事録化 → minutes.md
```

## 事前準備（初回のみ）

### 1. 依存パッケージ

```bash
uv sync --group minutes
```

`sounddevice` の動作には PortAudio が必要です:

```bash
brew install portaudio
```

### 2. 仮想オーディオ（相手の声を録るため）

```bash
brew install blackhole-2ch
```

インストール後、**音を聞きながら録音する**ために「マルチ出力装置」を作ります:

1. 「Audio MIDI設定」アプリを開く
2. 左下「＋」→「複数出力装置を作成」
3. 「BlackHole 2ch」と「自分のスピーカー/イヤホン」の両方にチェック
4. macOSのサウンド出力を、作成した「複数出力装置」に設定
   （これでスピーカーからも音が出つつ、BlackHoleにも音が流れる）

Zoom側の設定は不要です（システム音声を丸ごと拾うため）。

### 3. デバイス名の確認

```bash
python -m minutes.capture.recorder --list
```

一覧に出る BlackHole の正確な名前（例 `BlackHole 2ch`）を確認し、
必要なら `.env` に設定します:

```
MINUTES_SYSTEM_AUDIO_DEVICE=BlackHole 2ch
GEMINI_API_KEY=（既存の.envにあればそのままでOK）
```

### 4. 発言者名の設定

`minutes/speakers.json` の `"other"` を相手の名前かメールに書き換えます:

```json
{ "self": "自分", "other": "tanaka@example.com" }
```

## 使い方

### 会議中：録音

```bash
python -m minutes.capture.recorder --name 打合せ
```

`Ctrl+C` で停止。`recordings/<日時>_打合せ/` に `self.wav` と `others.wav` が保存されます。

### 会議後：議事録生成（一括）

```bash
# 最新の録音を自動処理
python -m minutes.pipeline

# フォルダ指定
python -m minutes.pipeline recordings/2026-07-26_1430_打合せ
```

完了すると同じフォルダに `transcript.json`（文字起こし）と `minutes.md`（議事録）ができます。

## 将来の拡張メモ

- **3人以上に対応**: `others.wav` が複数人ミックスになるため、`minutes/transcribe/` に
  話者分離（pyannote 等）の `diarize.py` を追加し、Speaker A/B/C を割り当てる。
- **話者名の自動特定**: Zoom画面のアクティブスピーカー名をOCRし、時刻で音声と突き合わせる。
- **リアルタイム化**: 録音を一定間隔で区切って逐次 Whisper→Gemini に流す。
