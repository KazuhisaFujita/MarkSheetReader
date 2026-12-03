# MarkSheet (OMR) CLI

固定レイアウトのマークシートを生成し、スキャン済みPDFまたは画像から解答を抽出して採点する Python CLI です。

このリポジトリは `src` レイアウトで構成されているため、ローカル実行時は `PYTHONPATH=src` を付けて起動します。

## できること

- マークシート PDF の生成
- 読み取り用テンプレートの生成
- スキャン済み PDF / PNG / JPG からのマーク抽出
- 学籍番号欄と解答欄の状態判定
- 採点結果の CSV / JSON / テキストレポート出力
- 複数選択や不確実判定のレビュー出力

## 前提環境

- Python 3.11 以上を推奨
- TeX Live
  - 既定では `platex + dvipdfmx` を使ってマークシート PDF を生成します
- macOS の場合、`pdf2image` フォールバックが必要なときだけ Poppler
  - `brew install poppler`

## セットアップ

### 1. 依存関係をインストール

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. CLI の呼び出し方法

このリポジトリはパッケージインストール前提ではないため、以降のコマンドは次の形式で実行します。

```bash
PYTHONPATH=src python -m marksheet <subcommand> ...
```

例:

```bash
PYTHONPATH=src python -m marksheet --help
```

## 推奨ディレクトリ構成

```text
config/
  answer_key.yaml
  exam_spec.yaml
  extract_config.yaml
  layout_config.yaml
  score_config.yaml
out/
  marksheet.pdf
  template.json
  exam_meta.json
scans/
  sample.pdf
out_extract/
out_score/
```

`out/` は帳票生成用、`out_extract/` は抽出結果用、`out_score/` は採点結果用に分けると見通しが良くなります。


## 使い方の例

40問のレイアウトをそのまま活用し4問の試験として採点する場合の使い方の例です。

### 答えの準備

システム上、マークシート側の問題数（抽出数＝40）と解答キー (`answer_key.yaml`) の問題数が一致していないと採点時にエラーになってしまう仕様があります。そのため、**最初の4問を25点とし、5問目以降（5〜40問目）の配点をすべて `0` 点にする**形で、`config/answer_key.yaml` を書き換えます。

これで、受験者が5問目以降に何をマークしても、あるいは空欄のままでも一切得点には影響せず、1〜4問目だけで100点満点の採点が行われるようになります！

（※ `answer_key.yaml` の1〜4問目の正答の数字だけ、実際のものに書き換えてくださいね）

### 次の手順

設定はこれだけで完了ですので、あとは次の節の説明にある通りの手順で進めていただくだけです。

**1. マークシートの生成（まだの場合）**
```bash
source .venv/bin/activate
PYTHONPATH=src python -m marksheet generate \
  --exam-spec config/exam_spec.yaml \
  --layout-config config/layout_config.yaml \
  --out-dir out
```
（`out/marksheet.pdf` を印刷して利用します）

**2. 回収・スキャン後、マークの抽出**
スキャンした回答を `scans/` などに入れた状態で実行します。
```bash
source .venv/bin/activate
PYTHONPATH=src python -m marksheet extract \
  --input scans \
  --template out/template.json \
  --config config/extract_config.yaml \
  --out-dir out_extract
```

**3. 採点の実行**
```bash
source .venv/bin/activate
PYTHONPATH=src python -m marksheet score \
  --extracted out_extract/extracted.jsonl \
  --answer-key config/answer_key.yaml \
  --config config/score_config.yaml \
  --out-dir out_score
```

これで全4問の試験として自動で `out_score/scores.csv` に成績が出力されます！


## 基本的な使い方

### 1. マークシートを生成する

```bash
PYTHONPATH=src python -m marksheet generate \
  --exam-spec config/exam_spec.yaml \
  --layout-config config/layout_config.yaml \
  --out-dir out
```

生成される主なファイル:

- `out/marksheet.pdf`
- `out/template.json`
- `out/exam_meta.json`

`marksheet.pdf` を印刷して配布し、`template.json` は後続の抽出処理で使います。

### 2. 解答用紙をスキャンする

ScanSnap などのスキャナは次の設定を推奨します。

- カラー
- 300dpi 以上
- PDF 保存を推奨
- スキャナ側の OCR は不要
- 色補正や背景除去は強くかけすぎない

スキャンしたファイルは `scans/` などのディレクトリへまとめて置きます。

入力として使えるもの:

- 単一 PDF
- 単一画像ファイル
- 画像や PDF が入ったディレクトリ

### 3. スキャン結果からマークを抽出する

```bash
PYTHONPATH=src python -m marksheet extract \
  --input scans \
  --template out/template.json \
  --config config/extract_config.yaml \
  --out-dir out_extract
```

生成される主なファイル:

- `out_extract/extracted.jsonl`
- `out_extract/extracted.csv`
- `out_extract/review.csv`
- `out_extract/review_images/`
- `out_extract/run_log.json`

補足:

- `review.csv` は人手確認が必要なページの一覧です
- `review_images/` には問題のある領域を赤枠で示した画像が出ます
- 同じ `out-dir` で再実行した場合、前回結果は実行開始時に掃除されます

### 4. 採点する

```bash
PYTHONPATH=src python -m marksheet score \
  --extracted out_extract/extracted.jsonl \
  --answer-key config/answer_key.yaml \
  --config config/score_config.yaml \
  --out-dir out_score
```

生成される主なファイル:

- `out_score/scores.csv`
- `out_score/per_question.csv`
- `out_score/score_report.json`
- `out_score/score_report.txt`

## コマンド一覧

### `generate`

マークシート PDF と読み取りテンプレートを生成します。

```bash
PYTHONPATH=src python -m marksheet generate \
  --exam-spec config/exam_spec.yaml \
  --layout-config config/layout_config.yaml \
  --out-dir out
```

引数:

- `--exam-spec`: 試験仕様ファイル
- `--layout-config`: レイアウト設定ファイル
- `--out-dir`: 出力先ディレクトリ

### `extract`

スキャン済みの答案から学籍番号と解答を読み取ります。

```bash
PYTHONPATH=src python -m marksheet extract \
  --input scans \
  --template out/template.json \
  --config config/extract_config.yaml \
  --out-dir out_extract
```

引数:

- `--input`: PDF、画像、またはそれらを含むディレクトリ
- `--template`: `generate` で作成した `template.json`
- `--config`: 抽出設定ファイル
- `--out-dir`: 出力先ディレクトリ

### `score`

抽出済み結果を正答表と照合して採点します。

```bash
PYTHONPATH=src python -m marksheet score \
  --extracted out_extract/extracted.jsonl \
  --answer-key config/answer_key.yaml \
  --config config/score_config.yaml \
  --out-dir out_score
```

引数:

- `--extracted`: `extract` の出力 `extracted.jsonl`
- `--answer-key`: 正答と配点の設定ファイル
- `--config`: 採点設定ファイル
- `--out-dir`: 出力先ディレクトリ

## 判定の見方

抽出結果の各設問や学籍番号桁には、主に次の状態が入ります。

- `OK`: 1 つに確定できた
- `BLANK`: 無記入
- `MULTI`: 複数選択
- `UNCERTAIN`: しきい値近傍で確定できない

現在の標準設定では:

- 無記入 `BLANK` は採点上 0 点
- 複数選択 `MULTI` は 0 点
- `UNCERTAIN` はレビュー対象

設定値は次のファイルで調整できます。

- `config/extract_config.yaml`
- `config/score_config.yaml`

## 実行例

`scans/` に答案 PDF が入っている状態で、生成から採点まで一通り実行する例です。

```bash
source .venv/bin/activate

PYTHONPATH=src python -m marksheet generate \
  --exam-spec config/exam_spec.yaml \
  --layout-config config/layout_config.yaml \
  --out-dir out

PYTHONPATH=src python -m marksheet extract \
  --input scans \
  --template out/template.json \
  --config config/extract_config.yaml \
  --out-dir out_extract

PYTHONPATH=src python -m marksheet score \
  --extracted out_extract/extracted.jsonl \
  --answer-key config/answer_key.yaml \
  --config config/score_config.yaml \
  --out-dir out_score
```

## 設定ファイル

- `config/exam_spec.yaml`
  - 問題数、列数、帳票メタ情報など
- `config/layout_config.yaml`
  - 余白、色、フォント、LaTeX エンジンなど
- `config/extract_config.yaml`
  - 二値化方式、しきい値、形態学処理、判定しきい値など
- `config/score_config.yaml`
  - 無記入や複数選択の得点ルールなど
- `config/answer_key.yaml`
  - 正答と配点

## 出力ファイルの見方

### `out/template.json`

読み取り領域の定義です。座標系は左上原点の正規化座標 `0..1` です。

### `out_extract/extracted.jsonl`

1 行ごとに 1 ページ分の抽出結果が入ります。

主な項目:

- `image_path`: 元入力ファイル
- `page_index`: PDF のページ番号
- `student_id`: 確定した学籍番号
- `student_id_digits`: 各桁の候補スコアと状態
- `answers`: 各設問の候補スコアと状態
- `flags`: 要確認理由

### `out_extract/extracted.csv`

`extracted.jsonl` を表計算向けに横持ちへ展開した CSV です。

主な項目:

- `student_id`: 確定した学籍番号
- `id_digit_1` 〜 `id_digit_8`: 学籍番号各桁の判定結果
- `q1` 〜 `qN`: 各設問の選択肢番号
- `q1_status` 〜 `qN_status`: 各設問の判定状態
- `flags`: 要確認理由

### `out_extract/review.csv`

手で確認すべきページだけを一覧にした CSV です。

### `out_score/scores.csv`

ページごとの総合点を出力します。

### `out_score/per_question.csv`

各設問ごとの判定、選択肢、正答、配点を出力します。

## トラブルシューティング

### `No module named marksheet` になる

`src` レイアウトのため、`PYTHONPATH=src` を付けてください。

```bash
PYTHONPATH=src python -m marksheet --help
```

### 採点時に `extracted.jsonl` がない

先に `extract` を実行してください。`score` は `extract` の出力を入力にします。

### 全く読めていないように見える

次を確認してください。

- 印刷した用紙が最新版の `out/marksheet.pdf` か
- スキャン設定がカラー / 300dpi 以上か
- 極端な画像補正をスキャナ側でかけていないか
- `out_extract/review.csv` と `out_extract/review_images/` に警告が出ていないか

### PDF 抽出が失敗する

通常は `PyMuPDF` を使うため追加セットアップは不要です。`pdf2image` へフォールバックする環境では Poppler を入れてください。

```bash
brew install poppler
```

## 実装上の補足

- 抽出では Blue チャンネルを使ったドロップアウト処理を行います
- 位置合わせは四隅の ArUco マーカーで行います
- 学籍番号欄と解答欄は別しきい値で判定します
- 不確実ケースは自動確定せずレビューへ回します
- このプログラムはAIエージェントにより自動で作成されています。

詳しい要件や設計意図は `REQUIREMENTS.md` を参照してください。
