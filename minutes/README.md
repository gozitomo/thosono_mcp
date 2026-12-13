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
- `MINUTES_MULTI_OUTPUT_DEVICE`（既定: `複数出力装置`）Web 画面から録音するとき、録音中だけ切り替える出力装置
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
- 起動中は iCloud Drive の受付フォルダも監視します（下記「iPhone から送る」）。監視しない場合は `--no-icloud`。
- 画面: 一覧（状態と経過時間）／新規（音声ファイルと参加人数）／録音（オンライン会議）／詳細（議事録・文字起こし・話者名）。
  話者名タブで名前を付けて保存すると、文字起こしを省略して議事録だけを作り直します。
- 議事録の表示に marked / DOMPurify を CDN（jsdelivr）から読み込むため、インターネット接続が必要です。
- セッションは `minutes/recordings/<日時>_MTG/` に保存され、タイトルや状態は同じフォルダの `job.json` に記録されます（フォルダ名には実名などを入れない）。CLI で作ったフォルダも一覧に表示されます。

### オンライン会議を録音する（Mac の2トラック録音）

一覧の「● 録音」から、自分の声（マイク → `self.wav`）と相手の声（システム音声 → `others.wav`）を別々に録音します。停止するとそのまま議事録化します（話者は「自分」と「相手」に分かれるので、人数の指定は不要）。

- 事前に「事前準備」の BlackHole と「複数出力装置」を用意しておきます。
- 録音中だけ macOS のサウンド出力を「複数出力装置」に切り替え、停止すると元の出力に戻します。切り替えには SwitchAudioSource を使います（`brew install switchaudio-osx`、推奨）。
  - 無い場合は手動で切り替えます。出力が「複数出力装置」以外のままだと、相手の声が録れないので録音を開始しません。
  - SwitchAudioSource があると、録音中に出力が変わったとき（Bluetooth イヤホンをつないだときなど）もすぐに警告します。
  - 装置の名前が違う場合は `MINUTES_MULTI_OUTPUT_DEVICE` で指定します（既定: `複数出力装置`）。
  - イヤホンで聞く場合は、「複数出力装置」にそのイヤホンも含めておきます。
- 録音画面に自分／相手の音量バーが出ます。相手が話しているのに相手のバーが動かないときは、出力の設定を確認してください。
- 一時停止中の音声は保存されません（2トラックとも同じ区間が抜けるので、ずれません）。
- 録音中は、文字起こしなどの重い処理を新しく始めません（CPU 負荷で録音が途切れないように）。順番待ちのジョブは録音を止めた後に処理されます。
- 録音中にサーバーを止めた場合（`Ctrl+C`）は、そこまでの録音を保存して「未処理」で残します。画面の「議事録を作る」で処理できます。
- ターミナルにマイクの使用許可が必要です（初回に macOS が確認します）。
- 録音中は2秒ごとに「録れていない」兆候を調べ、画面と macOS の通知（音付き）で知らせます。
  - 自分／相手の録音が止まった（マイクやイヤホンが外れた）→ 録音を止めて開始し直してください。
  - 自分のマイクが15秒以上まったくの無音（マイクの使用許可が無い）。
  - 相手が1分以上まったくの無音（出力の設定ミス。相手が黙っているだけのこともあります）。
  - 録音ファイルの書き込みエラー（ディスクの空き不足など）。
- 録音中にサーバーが落ちても、そこまでの音声は残ります。次に起動したときにエラーとして表示されるので、「続きから再実行」で議事録にできます。

録音の前に確認すること:
- 会議アプリ（Zoom・Teams など）のスピーカー設定を「システムと同じ」にします。特定のイヤホンを直接選んでいると、相手の声が BlackHole に届きません。
- イヤホンを使います。スピーカーで聞くと相手の声が自分のマイクにも入り、同じ発言が二重に文字起こしされます。
- 「複数出力装置」は macOS の音量キーで音量を変えられません。会議アプリ側で調整してください。
- 電源につないでおきます。スリープは防ぎますが、蓋を閉じると止まります。

### iPhone から送る（iCloud Drive の受付フォルダ）

Web サーバーの起動中、`iCloud Drive/議事録/受付/` に置いた音声を自動で議事録にします。Mac はどこからも接続を受けず、iCloud の同期だけでやり取りします。

1. iPhone のボイスメモで録音し、「共有 → ファイルに保存」で `iCloud Drive/議事録/受付/` に保存します（フォルダはサーバーの初回起動時に作られます）。
   ファイル名に `定例_5人` のように人数を入れると、話者分離の人数として使います。
2. Mac が同期を受け取ると、受付から `minutes/recordings/<日時>_MTG/` へ移して処理します（iCloud 上には音声を残しません）。
3. 完了すると `iCloud Drive/議事録/完了/<日時>_<タイトル>.md` に議事録が届きます（失敗時は `_エラー.txt`）。iPhone のファイルアプリで読めます。
4. 話者名の設定や作り直しは、Mac の Web 画面で行います。作り直した議事録も完了フォルダに上書きされます。

- 場所は環境変数 `MINUTES_ICLOUD_DIR` で変更できます（空にすると監視しません）。
- Mac の「ストレージを最適化」で音声がまだダウンロードされていない場合は、自動でダウンロードを要求します。

---

## セキュリティ

録音・文字起こし・議事録には会議参加者の発言や実名が含まれます。

### iCloud Drive 経由のやり取り

- 受付・完了フォルダの中身は iCloud を経由します。iPhone の「設定 → [自分の名前] → iCloud → **高度なデータ保護**」を有効にすると、iCloud Drive がエンドツーエンド暗号化され、Apple も中身を読めなくなります。
- 音声は取り込み後に受付から移動するので iCloud には残りません。完了フォルダの議事録は不要になったら削除してください。
- Apple アカウントの2段階認証を有効にしておきます（iCloud の乗っ取り＝議事録の閲覧になるため）。

### Web 画面の公開範囲

- サーバーは `127.0.0.1` でのみ待ち受け、LAN からもインターネットからも直接は届きません。Mac の外から Web 画面は開けません。
- アプリ側にはログインがありません（Mac にログインできる人＝使える人、という前提）。外部に公開する仕組みを足す場合は、先にアクセス制御を設計してください。

### データの扱い

- 録音・`transcript.json`・`speakers.json`・`minutes.md` は `minutes/recordings/` にだけ置きます（`.gitignore` 済み）。コミット前に `git status` で混ざっていないか確認します。
- Gemini に送るのは文字起こしテキストのみで、音声は Mac の外に出ません。ただし Gemini の無料枠は入力がサービス改善に使われる可能性があるため、実際の会議データを扱う前に有料枠か Vertex AI への切り替えを検討してください。

### API キーを `.env` に置かずに実行する（macOS キーチェーン）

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
- **Web 画面の拡張**: iPhone のブラウザ録音、Mac の2トラック録音の画面操作、将来の Firebase 移行（計画中）。
