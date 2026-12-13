# minutes — 会議 議事録パイプライン

オンライン会議（1対1の2トラック録音）および、録音済み音声ファイル（`.m4a` 等の複数人会議）から、文字起こし・話者分離・Gemini による議事録作成を行うパイプラインです。

> ⚠️ 相手の声を録音・文字起こしします。**会議冒頭で「議事録用に文字起こしします」と一言伝える**ことを推奨します。

---

## ディレクトリ構成

```text
minutes/
  pyproject.toml   # uv workspace メンバー（whisperx などの依存）
  README.md
  docs/            # 引き継ぎ書など
  scripts/         # 動作確認用スクリプト（test_record.py）
  src/minutes/     # パッケージ本体（capture / transcribe / summarize / config / pipeline / web）
  tests/           # テスト（uv run --package minutes pytest minutes/tests）
  recordings/      # 録音と生成物（.gitignore 済み）
```

---

## 仕組み

### パターンA：1対1オンライン会議（2トラック録音）
```text
[会議中]  マイク ──────────────────────→ self.wav
          相手の声（BlackHole 経由） ──→ others.wav

[会議後]  self.wav / others.wav
            → faster-whisper で文字起こし（src/minutes/transcribe/stt.py）
            → 時刻順にマージ（self / other ラベル）→ transcript.json
            → Gemini で議事録化（src/minutes/summarize/gemini.py）→ minutes.md
```

### パターンB：複数人会議・録音済み音声（`.m4a` 等）
```text
録音音声（例: meeting.m4a）
  → WhisperX で文字起こし ＋ アライメント ＋ pyannote 話者分離（src/minutes/transcribe/diarize.py）
  → speaker_1, speaker_2, ... ラベル付き transcript.json
  →（任意）会議フォルダの speakers.json で話者名を設定
  → Gemini で発言者付きの議事録を生成（src/minutes/summarize/gemini.py）→ minutes.md
```

---

## 事前準備（初回のみ）

コマンドはすべてプロジェクトルート（`thosono_mcp/`）で実行します。

### 1. 依存パッケージ
```bash
uv sync --all-packages
```
`minutes` はルートの uv workspace のメンバーです。`uv sync`（引数なし）はルートの Bot 用依存だけに揃えるため、minutes の依存が外れます。議事録機能を使うときは `--all-packages` を付けてください。

macOS で録音・音声読み込みを行うため、Homebrew で以下を導入します：
```bash
brew install portaudio ffmpeg
```

### 2. 仮想オーディオ（1対1で相手の声を録る場合）
```bash
brew install blackhole-2ch
```

インストール後、**音を聞きながら録音する**ために「複数出力装置」を作成します：
1. 「Audio MIDI設定」アプリを開く
2. 左下「＋」→「複数出力装置を作成」
3. 「BlackHole 2ch」と「自分のスピーカー/イヤホン」の両方にチェック
4. macOS のサウンド出力を、作成した「複数出力装置」に設定

### 3. デバイス名の確認（録音を使う場合）
```bash
uv run python -m minutes.capture.recorder --list
```
一覧に出る BlackHole の正確な名前を確認し、必要なら `.env` に設定します（既定値は `BlackHole 2ch`）。

### 4. 環境変数の設定
`.env` またはシェル環境変数に設定します：

```env
GEMINI_API_KEY="your_gemini_api_key"
HF_TOKEN="your_huggingface_token"            # 話者分離で必須（`hf auth login` 済みなら省略可）
```

その他、`minutes/src/minutes/config.py` では以下の環境変数で上書きできます：
- `MINUTES_MIC_DEVICE`（既定: OS既定入力）
- `MINUTES_SYSTEM_AUDIO_DEVICE`（既定: `BlackHole 2ch`）
- `MINUTES_WHISPER_MODEL`（既定: `large-v3`）2トラック方式（`stt.py`）のモデル
- `MINUTES_WHISPER_LANGUAGE`（既定: `ja`）
- `MINUTES_WHISPER_COMPUTE_TYPE`（既定: `int8`）
- `MINUTES_DIARIZE_WHISPER_MODEL`（既定: `large-v2`）話者分離方式（`diarize.py`）のモデル
- `MINUTES_DIARIZE_BATCH_SIZE`（既定: `4`）
- `MINUTES_DIARIZE_ALIGN_DEVICE`（既定: `cpu`）アライメントのデバイス
- `MINUTES_DIARIZE_DEVICE`（既定: `mps`）話者分離のデバイス（MPS が使えなければ CPU に自動で切り替え）
- `MINUTES_GEMINI_MODEL`（既定: `gemini-3.8-flash`）

---

## 使い方

### A. 1対1のオンライン会議を録音して議事録化する

#### 1. 会議中：録音
```bash
uv run python -m minutes.capture.recorder --name 打合せ
```
`Ctrl+C` で停止すると、`minutes/recordings/<日時>_打合せ/` に `self.wav` と `others.wav` が保存されます。

#### 2. 会議後：文字起こし＋議事録生成（一括）
```bash
# 最新の録音フォルダを自動選択して処理
uv run python -m minutes.pipeline

# フォルダを指定して処理
uv run python -m minutes.pipeline minutes/recordings/2026-07-26_1430_打合せ
```
完了すると同じフォルダに `transcript.json` と `minutes.md` が生成されます。

---

### B. 複数人会議・録音済み音声（`.m4a` 等）を議事録化する

#### 一括で実行する
```bash
uv run python -m minutes.pipeline minutes/recordings/<会議>/meeting.m4a --speakers 7
```
同じフォルダに `transcript.json` と `minutes.md` が生成されます。
人数は `--speakers`（固定）か、途中で人数が変わる会議なら `--min-speakers` / `--max-speakers`（範囲）で指定します。どちらも省略すると自動推定です。
フォルダを渡した場合は、`self.wav` / `others.wav` があれば A の2トラック方式、音声ファイルが1つだけなら話者分離で処理します。

`transcript.json` が既にあれば文字起こしは省略されます（やり直すときは `--force`）。
そのため、**一度実行 → `transcript.json` を見て `speakers.json` を書く → もう一度実行**すると、時間のかかる話者分離をやり直さずに名前入りの議事録を作り直せます。

以下は各段階を個別に実行する手順です。

#### 1. 文字起こし ＋ 話者分離
`minutes.transcribe.diarize` を実行します。人数の指定は一括実行と同じです（各ステップの開始・終了時刻と所要時間が出力されます）：
```bash
uv run python -m minutes.transcribe.diarize minutes/recordings/<会議>/meeting.m4a --speakers 7
```
同じフォルダに、`speaker_1`, `speaker_2`, ... が割り当てられた `transcript.json` が生成されます。

#### 2. 話者名の設定（任意）
会議フォルダ（`transcript.json` と同じ場所、例: `minutes/recordings/<会議>/speakers.json`）に、話者ラベルと実名の対応を書きます。
- 書かなかったラベルは `speaker_N` のまま議事録に載ります。ファイルが無ければ全員ラベルのままです。
- 話者分離で1人が複数ラベルに分かれた場合は、両方に同じ名前を書けばまとまります。
- 1対1の2トラック録音では `{"self": "自分", "other": "田中"}` のように書きます。
- `recordings/` は `.gitignore` 済みなので、実名はコミットされません。

```json
{
  "speaker_1": "山田",
  "speaker_2": "佐藤"
}
```

#### 3. 議事録生成
```bash
uv run python -m minutes.summarize.gemini minutes/recordings/<会議>
```
同じフォルダに `minutes.md` が生成されます。

---

## Web 画面

Mac でサーバーを起動し、ブラウザから音声のアップロード・進捗確認・話者名の設定・議事録の再生成を行います。
長時間の処理が走るので、**エディタから切り離したターミナル**で起動してください。

```bash
uv run python -m minutes.web            # ブラウザで http://127.0.0.1:8765 を開く（API 一覧は /docs）
```

- `127.0.0.1` でのみ待ち受けます。アプリ側に認証が無いので、LAN やインターネットへ直接公開しないでください。
- iPhone から使う場合は Tailscale の `tailscale serve --bg 8765` で、自分の端末（tailnet）にだけ HTTPS で公開します（`tailscale funnel` は使わない）。
- 画面: 一覧（状態と経過時間）／新規（音声ファイルと参加人数）／詳細（議事録・文字起こし・話者名）。
  話者名タブで名前を付けて保存すると、文字起こしを省略して議事録だけを作り直します。
- 議事録の表示に marked / DOMPurify を CDN（jsdelivr）から読み込むため、インターネット接続が必要です。
- セッションは `minutes/recordings/<セッション>/` に保存され、状態は同じフォルダの `job.json` に記録されます。CLI で作ったフォルダも一覧に表示されます。

---

## セキュリティ：API キーを `.env` に置かずに実行する例（macOS キーチェーン）

`.env` に `GEMINI_API_KEY` を平文で保存したくない場合は、macOS キーチェーンに登録して実行時だけ環境変数へ渡せます。

```bash
# 初回登録（-w の後にプロンプトが出るのでキーを入力）
security add-generic-password -a "$USER" -s "thosono_mcp_gemini" -w

# 実行時
export GEMINI_API_KEY="$(security find-generic-password -a "$USER" -s "thosono_mcp_gemini" -w)"
uv run python -m minutes.summarize.gemini minutes/recordings/<会議>
unset GEMINI_API_KEY
```

---

## 今後の拡張アイデア

- **10分チャンクの逐次処理＋話者統合**: 長時間会議を10分単位で分割して `diarize`（`return_embeddings=True`）し、話者埋め込みベクトルを統合してリアルタイムに近づける。
- **Web UI 化**: 録音操作・ファイルアップロード・議事録プレビューをブラウザ（PC / iPhone）から行える画面の追加。
