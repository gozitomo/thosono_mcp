# 議事録パイプライン 引き継ぎ書

作成日: 2026-12-10 / 対象: `minutes/`（話者分離つき議事録作成）

> このファイルには実名・トークン・請求先IDなどの機密情報を書かないこと。

## 1. 目的と現状

スマホのボイスメモ（m4a）や録音ファイルから、**話者分離つきの議事録**を作る。
現状は **Mac 上の CLI だけ**で動く。クラウド化・画面化は設計済みだが未着手。

```
音声(m4a) → whisperx 文字起こし → アライメント → 話者分離(pyannote)
          → transcript.json → Gemini で議事録化 → minutes.md
```

## 2. 構成

| ファイル | 役割 |
|---|---|
| `minutes/src/minutes/transcribe/diarize.py` | whisperx による文字起こし＋話者分離。`transcript.json` を出力 |
| `minutes/src/minutes/transcribe/stt.py` | 旧: faster-whisper で `self.wav` / `others.wav` を文字起こし（1対1オンライン用） |
| `minutes/src/minutes/summarize/gemini.py` | `transcript.json` → `minutes.md`（Gemini）。プロンプトは話者帰属を重視 |
| `minutes/src/minutes/capture/recorder.py` | PC録音（BlackHole + マイクの2トラック） |
| `minutes/src/minutes/pipeline.py` | 一括実行。音声ファイル／フォルダから方式（diarize / 2トラック）を判定して minutes.md まで通す |
| `minutes/src/minutes/config.py` | 設定。`.env` を自前パーサで読む |
| `minutes/recordings/` | 録音と生成物（`.gitignore` 済み。コミットしない） |

`minutes/` はルートの uv workspace のメンバー（`minutes/pyproject.toml` に依存を定義、src レイアウト）。本番の Docker イメージには入らない（`.dockerignore` で除外）。
手元で使うときは `uv sync --all-packages`（引数なしの `uv sync` は minutes の依存を外す）。
動作確認用の2トラック録音は `uv run python minutes/scripts/test_record.py 10`。

## 3. 使い方

### 対面（ボイスメモ）
```bash
HF_HUB_OFFLINE=1 PYTORCH_ENABLE_MPS_FALLBACK=1 caffeinate -i \
  uv run python -m minutes.transcribe.diarize minutes/recordings/<会議>/<音声>.m4a --speakers <人数> 2>&1 | tee diarize.log
```
- `transcript.json` が音声と同じフォルダに出る。
- `--speakers` は**固定人数**。人数が途中で変わる会議は `--min-speakers` / `--max-speakers` で範囲指定。どれも省略すると自動推定（2026-12-13 に既定の 2 人をやめた）。

### 議事録化だけ
```bash
uv run python -m minutes.summarize.gemini minutes/recordings/<会議>
```
### 一括（音声 → minutes.md）
```bash
HF_HUB_OFFLINE=1 PYTORCH_ENABLE_MPS_FALLBACK=1 caffeinate -i \
  uv run python -m minutes.pipeline minutes/recordings/<会議>/<音声>.m4a --speakers <人数> 2>&1 | tee pipeline.log
```
- `transcript.json` があれば文字起こしを省略する（`--force` でやり直し）。`speakers.json` を書いてから再実行すれば議事録だけ作り直せる。
- 人数の指定（`--speakers` / `--min-speakers` / `--max-speakers`）は `diarize` 単体と同じ。

## 4. 性能（M4 MacBook Air / 90分の会議）

| 段階 | 以前(CPU) | 現在 | 備考 |
|---|---|---|---|
| 文字起こし | 約29分 | 約23分 | faster-whisper large-v2 / CPU / int8 / batch 4。**Metal非対応** |
| アライメント | 約3.7分 | 約2.8分 | CPU |
| 話者分離 | 約43分 | **約5.7分** | `device="mps"` で約7.6倍速 |
| 合計 | 約76分 | **約32分** | 実時間比 約0.35 |

- 各段階に `_log_step` で開始・終了時刻と所要時間を出している。
- 時刻（壁時計）と所要時間がずれていたら**スリープしていた**証拠。`caffeinate -i` ＋電源接続で防ぐ。
- 今後の最大ボトルネックは文字起こし（全体の約7割）。

## 5. 決定事項・方針

- **対面は別コマンド**（ファイル入力）、オンライン1対1は従来の2トラック方式。
- 話者ラベルは登場順に `speaker_1, speaker_2…` へ付け替え。**名前の対応は会議ごと**に持つ（下記未実装）。
- 秘密情報は**プロジェクトフォルダに置かない**方針（AIエディタに読まれるため）。
  - GCP: `gcloud auth application-default login`（鍵ファイルは作らない）。
  - Hugging Face: `hf auth login`（ホーム配下）。`.env` に置く場合も `.gitignore` 済みか確認。
- 実名・録音・生成物はコミットしない。計画書（`*plan.md`、`.gitignore` 済み）もコミットしない。
- Web 画面は**まず「A. Mac ローカルサーバー」で作り、将来「B. Firebase 郵便受け方式」へ移行する**（2026-12-13 決定）。ネイティブアプリは不要（Web画面）。
  - A: Mac の FastAPI（127.0.0.1）を `tailscale serve` で tailnet にだけ HTTPS 公開し、iPhone から使う。録音データは Mac の外に出ない。`tailscale funnel` は使わない。
  - B: iPhone → Storage にアップロード + Firestore にジョブ登録 → Mac のワーカーが拾って処理 → 結果を書き戻し → 画面で確認（Mac は外部公開しない）。
  - 移行しやすいよう、ジョブの状態・データの形は A の段階から B と同じにし、保存先（JobStore / BlobStore）を差し替え可能にする。
  - 詳細は計画書 `議事録UI-plan.md`（`.gitignore` 済み、リポジトリ直下）。
- 音声を丸ごと Gemini に渡す方式は試したが、話者の区別がうまくいかなかった（プロンプトの改善余地はあるが優先度は低い）。
  → 話者分離はローカル（whisperx + pyannote）で行い、Mac ワーカー前提の「郵便受け方式」で進める（2026-12-13 決定）。
  再挑戦するなら、音声と話者分離済みの transcript.json を一緒に渡し、誤変換の補正だけを Gemini に任せる案。

## 6. Google Cloud の状態

| プロジェクト | 状態 | 役割 |
|---|---|---|
| `thosono-gemini`（`gen-lang-client-…`） | **課金リンク解除済み（無料枠）**。AI Studio が自動作成。ライター権限のみ（当初オーナー不在） | Gemini の API キーを持つだけ。`ais-gemini-key-…` サービスアカウントは**削除・流用しない** |
| `thosono-minutes` | 課金リンク済み（請求先アカウント名 `thosono`）。自分がオーナー。フォルダ配下。Storage / Firestore API を有効化済み | 議事録基盤（Storage・Firestore・将来の Hosting/Auth・ワーカー用SA） |

- 予算アラート: 請求先アカウント単位で作成（アラートのみで上限ではない）。**作成済みか要再確認**。
- Gemini 無料枠は入力が改善に使われる可能性がある。実会議データを渡す前に規約を確認し、有料枠 or `thosono-minutes` 上の Vertex AI（APIキー不要）への移行を検討。
- `thosono-minutes` の自分のオーナー権限は過剰（警告あり）。完成後はワーカー用サービスアカウント＋なりすまし（`--impersonate-service-account`、鍵ファイルなし）で最小権限にする。外す前に他のオーナーがいるか確認。

## 7. 未実装・TODO（優先順）

1. ~~会議ごとの話者名対応~~（2026-12-13 対応済み）: `gemini.py` は `recordings/<会議>/speakers.json` を読む。無い・書かれていないラベルは `speaker_N` のまま。参加者は登場順。
   - 将来は画面で入力 → Firestore のジョブドキュメント `speakerMap` に保存。
2. **文字起こしの高速化**（次に着手予定）: `mlx-whisper`（Metal）への置き換えを試す。
   - whisperx の `align` / `assign_word_speakers` に渡せる形（`segments` の `text/start/end`）へ変換する想定（要検証）。
   - 他に `large-v3-turbo` / `medium`、`batch_size` 増。日本語精度は同じ音声で聴き比べる。
3. ~~`pipeline.py` の整理~~（2026-12-13 対応済み）: 入力から方式を判定して `run()` 1関数で minutes.md まで通す。`stt.transcribe_session` は音声が無ければ空の `transcript.json` を書かずにエラーにする。
4. ~~`diarize.py` の整理~~（2026-12-13 対応済み）: HF_TOKEN チェックを関数内へ（`hf auth login` の保存トークンも可、文字起こし前に確認）。モデル・バッチ・デバイスを `config`（`MINUTES_DIARIZE_*`）へ。`--min-speakers / --max-speakers` 追加。
   - 残: アライメントを `mps` にする検証（`MINUTES_DIARIZE_ALIGN_DEVICE=mps` で試せる）。
5. **ハルシネーション対策**: 聞き取れない区間で同じ句が延々と繰り返される（例: 「…?」×数十回）。長すぎる `text` や繰り返しを検出して除外/`（聞き取り不能）` にする後処理。
6. 話者分離と文字起こしの**並列化**（話者分離がGPU、文字起こしがCPUなので可能。現在の効果は約5.7分分で小さめ）。
7. **Web 画面（A）**: 計画書のステップ 1〜4（ジョブ基盤と API → UI → iCloud 受付フォルダで iPhone から送る → Mac 2トラック録音の画面操作）。iPhone のブラウザ録音は HTTPS が必要なので B（8.）で対応。
   - ステップ1（ジョブ基盤と API）は 2026-12-13 実装済み: `minutes/src/minutes/web/`（`store.py` = JobStore/BlobStore のローカル実装、`worker.py` = 1件ずつ処理するワーカー、`app.py` = API）。起動は `uv run python -m minutes.web`。テストは `uv run --package minutes pytest minutes/tests`。
   - `pipeline.run(on_progress=...)` / `diarize_file(on_step=...)` で段階ごとの進捗を受け取れる。
   - ステップ2（画面）は 2026-12-13 実装済み: `minutes/src/minutes/web/static/index.html`（単一 HTML + Vanilla JS。ビルド不要）。一覧／新規アップロード／詳細（議事録・文字起こし・話者名）。API 呼び出しは先頭の `api` オブジェクトに集約（B ではここを Firebase SDK に差し替え）。
   - ステップ3は **Tailscale ではなく iCloud Drive の受付フォルダ方式**に変更して 2026-12-13 実装済み（`minutes/src/minutes/web/inbox.py`）。iPhone のボイスメモを `iCloud Drive/議事録/受付/` に保存 → Web サーバーが取り込んで処理 → `議事録/完了/` に .md を書き戻す。Mac はどこからも接続を受けない（Tailscale は使わないことにした）。
   - ステップ4（Mac 2トラック録音の画面操作）は 2026-12-13 実装済み（`minutes/src/minutes/web/recording.py`、`capture/recorder.py` の `TwoTrackRecorder`）。一時停止／再開、音量バー、録音中だけ出力を「複数出力装置」に切り替え（`SwitchAudioSource`）、録音中は新しいジョブを始めない。停止で two_track のジョブに登録。
   - セッションのフォルダ名は「日時_MTG」（タイトルは job.json のみ）。既存フォルダも 2026-12-13 に「日時_MTG」へ改名済み（debu7 / debu9 を除く）。
8. クラウド基盤への移行（B）（Firestore を **東京 `asia-northeast1`** で作成、Storage バケットも同ロケーション — ロケーションは後から変更不可）、Auth、セキュリティルール（自分だけ読み書き）、音声の自動削除（ライフサイクル）、Web画面、ワーカー、iPhone のブラウザ録音。

## 8. 既知の問題・注意

- `torchcodec is not installed correctly` の警告: Homebrew の ffmpeg が 9 系で torchcodec（4〜7対応）と合わない。**実害なし**（whisperx は ffmpeg コマンドで読み込む）。消すなら `ffmpeg@7` ＋ `DYLD_FALLBACK_LIBRARY_PATH`（`.env` では効かない）。
- 毎回 Hugging Face へ問い合わせてタイムアウト警告が出る → モデル取得済みなら `HF_HUB_OFFLINE=1`。
- `std(): degrees of freedom` 警告は無視してよい。
- 長時間処理は**エディタ/エージェントから切り離した単独ターミナル**で実行する（`^C` が送られて中断された事例あり）。
- 話者分離は過剰に分かれることがある（9ラベル / 実際は7〜8人）。名前対応で吸収する。
- Cloud Run の HTTP リクエスト上限（約32MiB）を超えるため、音声のクラウド送信は Storage への直接アップロードにする。
- Gemini の料金・モデル名は変わりやすい。実装前に公式の料金ページで確認。

## 9. コミット前チェック

- 実名入りの `speakers.json`、`recordings/`、`*.log`、`.env`、計画書（`*plan.md`）を含めない。
- `git add -A` を避け、ファイルを明示して追加。`git diff --cached` で確認。
- 過去のコミットの `speakers.json` はダミー値のみ（実名は履歴に入っていない）。
