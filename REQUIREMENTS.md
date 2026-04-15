# マークシート自動読み取り・採点システム 要件定義書（現行実装準拠）

## 1. 目的
スキャン済みのマークシート画像またはPDFから、PythonベースのCLIでマーク抽出と採点を行い、結果をCSV・JSON・テキストで出力する。  
専用OMR機器は使わず、一般的なスキャナで取り込んだデータを対象とする。誤判定を避けるため、不確実なケースはレビュー対象として分離する。

## 2. スコープ
### 2.1 対象
- マークシートPDF生成
- 読み取りテンプレート生成
- スキャン済みPDF・画像からのマーク抽出
- 学籍番号8桁のマーク読取り
- 設問数可変の6択解答読取り
- 正答表との照合による採点
- 要確認ページのCSV・注釈画像出力
- 設定ハッシュや実行ログの保存

### 2.2 対象外
- 氏名欄のOCR
- 記述式採点
- GUI
- QRコードからの情報復元

## 3. 前提・仕様
### 3.1 帳票仕様
- 用紙はA4
- 向きは `layout_config.yaml` の `page_orientation` に従う
- マーク形状は四角
- 学籍番号欄は8桁固定、各桁10候補固定
- 設問数は `exam_spec.yaml` の `question_count` で指定する
- 選択肢数は実装上6択固定
- 選択肢表示は `1` から `6`
- 氏名欄は手書き欄として保持し、抽出対象外
- 四隅に ArUco マーカーを配置して位置合わせを行う

### 3.2 色と印刷
- 枠線・文字・マーク枠は薄いシアン系を前提とする
- 既定値は `text_color: [0, 255, 255]`、`bubble_stroke_color: [0, 1, 1]`
- ArUco マーカーは黒で出力する
- QRコードを有効にした場合は黒で出力する

### 3.3 入力運用
- 入力は単一PDF、単一画像、またはそれらを含むディレクトリ
- 推奨スキャン条件はカラー、300dpi以上
- 180度回転を含む向きの差異は ArUco ベースの位置合わせで吸収する

## 4. コマンド構成
- `generate`: マークシートPDFとテンプレートを生成
- `extract`: スキャン結果から学籍番号と解答を抽出
- `score`: 抽出結果を採点

## 5. 機能要件

## 5.1 `generate`
### 5.1.1 入力
- `exam_spec.yaml`
  - `exam_id`
  - `version`
  - `title`
  - `subject`
  - `date`
  - `question_count`
- `layout_config.yaml`
  - 余白、座標、色、フォント
  - ArUco 辞書
  - 描画エンジン設定
  - QRコード有効可否

### 5.1.2 出力
- `marksheet.pdf`
- `template.json`
- `exam_meta.json`
- `aruco_*.png`
  - LaTeX生成時の中間生成物として出る

### 5.1.3 レイアウト要件
- ArUco マーカーを四隅に固定配置する
  - `tl: 0`
  - `tr: 1`
  - `br: 2`
  - `bl: 3`
- ヘッダにタイトル、試験ID、科目、実施日を出力する
- 学籍番号欄を8列構成で配置する
- 各学籍番号列に記入欄と 0 から 9 のマーク枠を配置する
- 氏名欄を1つ配置する
- 注意書きを4行出力する
- 設問欄は `question_column_count` 列、`question_rows_per_column` 行をもとに配置する
- 各設問で `問1` のような設問番号と、枠内中央の `1` から `6` を出力する
- `qr_enabled: true` の場合のみ QR コードを出力する

### 5.1.4 描画エンジン
- `render_engine != "latex"` の場合は ReportLab で直接PDF生成する
- `render_engine == "latex"` の場合は TeX を生成し、設定に応じてコンパイルする
- 既定では `platex + dvipdfmx` を用いる

## 5.2 `extract`
### 5.2.1 入力
- スキャン結果
- `template.json` または YAML テンプレート
- `extract_config.yaml`

### 5.2.2 出力
- `extracted.jsonl`
- `extracted.csv`
- `review.csv`
- `review_images/`
- `run_log.json`

### 5.2.3 抽出処理
1. 入力ページを走査する
2. PDF入力は PyMuPDF で画像化する
3. PyMuPDF で失敗した場合は `pdf2image` にフォールバックする
4. ArUco を検出してホモグラフィを計算する
5. 射影変換でテンプレ座標系へワープする
6. 青チャンネルベースでドロップアウト処理する
7. 各マーク領域の `fill_score` を計算する
8. 学籍番号欄と設問欄を `OK` / `BLANK` / `MULTI` / `UNCERTAIN` で判定する
9. 要確認ページがあれば注釈画像を保存する
10. JSONL、CSV、レビューCSV、実行ログを保存する

### 5.2.4 ドロップアウト処理
- 入力画像は OpenCV の BGR として扱う
- 青チャンネルを利用して二値化する
- `marksheet.pdf` が同じディレクトリにある場合は、参照PDFの青チャンネルとの差分も利用する
- 二値化方式は `extract_config.yaml` で設定可能
  - 固定閾値
  - 適応閾値
- モルフォロジー処理は設定で有効化できる

### 5.2.5 判定仕様
- 各領域に対して `fill_score` を算出する
- 判定結果は以下のいずれか
  - `OK`
  - `BLANK`
  - `MULTI`
  - `UNCERTAIN`
- 学籍番号は全桁が `OK` のときだけ `student_id` として確定する
- 設問の `choice` は内部的には 0 始まりで保持する
- CSVや採点出力では 1 始まり表示に変換する

### 5.2.6 要確認条件
- ArUco 検出失敗
- マーカー不足
- ホモグラフィ失敗
- アライメント品質低下
- 学籍番号の任意桁が `OK` 以外
- 任意設問が `MULTI` または `UNCERTAIN`

### 5.2.7 レビュー出力
- `review.csv` は要確認ページのみ出力する
- `review_images/` には赤枠付き画像を保存する
- 学籍番号に問題がある場合は学籍番号領域全体を注釈対象にする
- 設問に問題がある場合は該当設問の先頭選択肢領域にラベルを付与する

## 5.3 `score`
### 5.3.1 入力
- `extracted.jsonl`
- `answer_key.yaml`
- `score_config.yaml`

### 5.3.2 出力
- `scores.csv`
- `per_question.csv`
- `score_report.json`
- `score_report.txt`

### 5.3.3 採点仕様
- 正答は数値文字列でも英字でも指定できる
- `correct: "1"` は選択肢1を意味する
- `correct: "A"` のような指定も内部変換で扱える
- `OK` かつ正答一致の場合に配点加算する
- `BLANK` は `blank_points` を適用する
- `MULTI` は `multi_points` を適用し、設問フラグに `MULTI` を付与する
- `UNCERTAIN` は `uncertain_policy` が `zero` なら 0 点、それ以外は要確認扱いにする

## 6. データ要件

### 6.1 `template.json`
- `schema_version`
- `page_size`
- `coordinate_system`
  - 現行実装では `normalized_0_1`
- `aruco`
  - `dictionary`
  - `corner_ids`
  - `regions`
- `student_id_regions[8][10]`
- `name_box_region`
- `question_regions[question_count][6]`
- `question_count`
- `qr_region`

### 6.2 `extracted.jsonl`
- `schema_version`
- `image_path`
- `page_index`
- `exam_id`
  - 現行実装では未設定のまま `null`
- `version`
  - 現行実装では未設定のまま `null`
- `student_id`
- `student_id_digits`
  - 各桁について `scores`, `status`, `choice`
- `answers`
  - 各設問について `scores`, `status`, `choice`
- `flags`
- `alignment_quality`
- `extract_config_hash`

### 6.3 `extracted.csv`
- 1行1ページ
- 固定列
  - `image_path`
  - `page_index`
  - `student_id`
  - `flags`
- 学籍番号列
  - `id_digit_1` から `id_digit_8`
  - `id_digit_1_status` から `id_digit_8_status`
- 設問列
  - `q1` から `qN`
  - `q1_status` から `qN_status`

### 6.4 `review.csv`
- `image_path`
- `page_index`
- `reason`
- `exam_id`
- `version`
- `student_id`

### 6.5 `scores.csv`
- `image_path`
- `page_index`
- `exam_id`
- `version`
- `student_id`
- `total_score`
- `flags`

### 6.6 `per_question.csv`
- `image_path`
- `page_index`
- `student_id`
- `question`
- `status`
- `choice`
- `correct`
- `points`
- `flags`

### 6.7 `score_report.json`
- `generated_at`
- `count`
- `average`
- `variance`
- `flagged`

## 7. 非機能要件
### 7.1 安全性
- 不確実な結果は確定よりレビューを優先する
- 要確認理由は `flags` またはレビューCSVで追跡できること

### 7.2 再現性
- `exam_meta.json` に試験仕様とレイアウト設定のハッシュを残す
- `run_log.json` に抽出設定ハッシュと統計情報を残す
- 同一入力・同一設定では同一結果を再現できることを目指す

### 7.3 保守性
- 各工程は独立したCLIサブコマンドで実行できる
- レイアウトや閾値は設定ファイルで調整できる
- スキーマに `schema_version` を持つ

### 7.4 実行環境
- Python 3 系で動作する
- 依存ライブラリとして OpenCV、PyMuPDF、pdf2image、ReportLab、qrcode、PyYAML 等を用いる
- LaTeXレンダリングでは TeX Live 系ツールを前提とする
- Docker 実行を考慮し `Dockerfile` を含む

## 8. 例外・エラー処理
- ArUco 未検出時は当該ページをレビュー対象として継続処理する
- PDF画像化で PyMuPDF が失敗した場合は `pdf2image` を試行する
- `pdf2image` も使えない場合は実行時エラーとする
- 一部ページで失敗しても他ページの処理は継続する

## 9. 受入基準
### 9.1 正常系
- `generate` 実行で `marksheet.pdf` と `template.json` が生成される
- 生成PDFに ArUco、学籍番号欄、氏名欄、設問欄、注意書きが含まれる
- `extract` 実行で `extracted.jsonl`、`extracted.csv`、`run_log.json` が生成される
- `score` 実行で `scores.csv`、`per_question.csv`、`score_report.json`、`score_report.txt` が生成される

### 9.2 異常系
- 要確認ページでは `review.csv` と `review_images/` が生成される
- 学籍番号不備や複数選択は `flags` に反映される
- 一部ページで位置合わせに失敗しても残りページの処理は継続される

## 10. 補足
- 現行サンプル設定では `question_count: 40`
- 要件上は設問数可変だが、選択肢数は6択固定
- 試験IDや版情報は生成物には含まれるが、抽出処理ではまだ自動復元していない
