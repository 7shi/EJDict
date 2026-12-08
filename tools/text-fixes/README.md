# 訳語の誤りの修正

`src/` の訳語に見付かった誤り 376 語の修正。

| ファイル | 内容 |
| :-- | :-- |
| `fixes.txt` | 修正の記録 (修正前と修正後の行、必要なものには理由) |
| `fixes-pos.txt` | 品詞付けのための区分の修正の記録 (形式は `fixes.txt` と同じ。後述) |
| `tag.tsv` | LLM の調査や人の判断で区分に付けると決めた品詞以外のタグ (形式は `pos.tsv` と同じ。後述) |
| `tag-combined.tsv` | 組み合わせのラベル (《米話》など) と分けた形 (置き換えの記録。後述) |
| `pos.tsv` | 訳語の区分ごとの品詞 (後述) |
| `scripts/apply.py` | `fixes.txt` を `src/` に適用する (ほかのファイルに依存しない) |
| `scripts/check.py` | `fixes.txt` を作る。誤りの検出 (機械的な検査と LLM)、LLM の修正案、2 つのモデルの突き合わせ、採否の記録 |
| `scripts/pos.py` | 訳語の区分ごとに品詞を付ける。品詞と同時に区分の誤りと修正案を LLM に出させ、2 つのモデルを突き合わせ、採否を記録し、`fixes-pos.txt` と `pos.tsv` を書き出す |
| `scripts/pos_tags.py` | `pos.tsv` を今の `src/` のタグ (`tags.tsv` の記法) に合わせて更新する |
| `scripts/pos_redo.py` | `pos_tags.py` の規則で決まらない一部の区分 (略語・注記だけの区分など) の品詞を LLM で付け直す |
| `scripts/uc_scan.py` | 《U》《C》の付いていない名詞の区分の可算・不可算を、ローカル LLM で調べ、採ると決めた値を `pos.tsv` に当てる |
| `scripts/tags_survey.py` | `tags.tsv` の品詞以外のタグが `src/` にどう付いているかを数える (調査だけで、値は変えない) |
| `scripts/tags_fix.py` | 品詞以外のタグを機械的な規則と `tag.tsv` で `src/` に入れて整える (作者の承認の後) |
| `scripts/tags_scan.py` | `tags.tsv` の品詞以外のタグの付け漏れを、ローカル LLM で `src/` の全体から探す (候補を集めるだけ) |
| `scripts/common.py` | `check.py` と `pos.py` に共通の定義 (`src/` の読み込み、区分への分割、誤りの種類など) |
| `scripts/llm.py` | ローカル LLM を呼び出すモジュール |
| `PROMPT.md` | `check.py`・`pos.py`・`pos_redo.py`・`tags_scan.py`・`uc_scan.py` が LLM に送るプロンプト (サブコマンドごとの節) |

スクリプトはすべて Python の標準ライブラリだけで動く。作業中のデータ (誤りの一覧 `issues.tsv`、採否の記録 `decisions.tsv`、モデルの出力 `work/`) はリポジトリには含めない。

## 作り方

品詞付けの作業 (訳語の区分ごとに品詞を付ける試み) の途中で見付かった誤りを直したもの。Claude Opus 5.5 が全体の進行 (orchestrator) を担った。ライセンスへの配慮から、修正の文面は Claude Opus 5.5 ではなく、次の 2 つのローカル LLM に書かせた。

- Qwen3.8-Flash-Next (Strata、ISTA-DASLab GSQ-RCO GGUF の IQ3_S)
- Gemma 4 31B (Ollama、`gemma4:31b-it-qat`)

1. **誤りの検出：** `check.py` の検出と、品詞付けの際に 2 つの LLM が示した問題を、Claude Opus 5.5 がすべて確認し、誤りと判定したものを一覧にした。品詞付けのスクリプトはここには含めない。
2. **修正案：** 誤りの箇所と種類を示して、2 つの LLM にそれぞれ修正後の行を出させた。
3. **採否：** 2 つの案を突き合わせた一覧で Claude Opus 5.5 が案を比べ、適切な方を採った。どちらも採らなかったものは、採らなかった理由を添えて出させ直した (最大 5 周)。
4. **確認：** 書き出した `fixes.txt` を人が確認し、必要なものは直した。

Claude Opus 5.5 が書いたのは、誤りの判定、案の採否、`fixes.txt` の理由の行だけで、訳語の文面は書いていない。訳語の文面は、2 つの LLM の案か、確認の際に人が直したもの。

## 誤りの種類

| 種類 | 意味 |
| :-- | :-- |
| 訳語と見出し語の不一致 | 訳語の品詞や内容が見出し語と合わない |
| 取り違え | 別の語 (綴りの似た語など) の訳語が入っている |
| 区切りの不足 | 別の語義が「・」や空白などでつながり、` / ` で区切られていない |
| 区切りの過剰 | 用法の注記 (〈C〉、《名詞の前にのみ用いて》など) や訳語の一部だけが、` / ` で切り離されて 1 つの区分になっている |
| 括弧の巻き込み | 閉じていない括弧が、後の区分を巻き込んでいる |
| 括弧 | 括弧の対応の崩れ (後の区分を巻き込まないもの) |
| 重複 | 同じ訳語の区分が重複している |
| 欠落 | 訳語が抜けている、または途中で切れている (注記や構文の表示だけが残り、対応する訳語がない区分を含む) |
| 注釈の混入 | 辞書の訳語でない説明文や感想が入っている |
| 誤字 | 誤字・脱字 |
| 文法 | 「…を～を」のような助詞の誤りなど |
| 書式 | 先頭・末尾の「・」、末尾のピリオド、『』の中の読点、「…を」の「…」の抜け、括弧の中の ` / ` など |
| 見出し語の綴りの誤り | 見出し語の綴りが誤っている |

## `fixes.txt` の形式

- `## <誤りの種類>` の行は種類の見出し。それ以外の `#` で始まる行は注記。
- 1 つの修正は、`- ` に続く修正前の行と `+ ` に続く修正後の行の 2 行で、修正ごとに空行で区切る。行は `src/` と同じ「見出し語<TAB>訳語」。
- 1 つの見出し語に複数の種類の誤りがあるものは、主な種類の節に置く。
- 区分の削除や訳語の書き換えなど、修正前後の行と種類だけでは意図が分からない修正には、`-` の行の前に理由を 1 行置く。節の中は理由のある修正を先に置き、すべての修正に理由がある節はファイルの先頭に置く。

例:

```
## 訳語と見出し語の不一致

名詞の形で、形容詞の見出し語に合わない。形容詞の形にすると他の区分と同じになるので削除
- fissile	分裂しやすい / 核分裂性の / 分裂性 / 核分裂性
+ fissile	分裂しやすい / 核分裂性の
```

## 手順

リポジトリの最上位で実行する。LLM の接続先は環境変数 `STRATA_HOST`、`OLLAMA_HOST` で指定する。

1. 誤りの候補を検出し、確認して誤りを `issues.tsv` (見出し語<TAB>区分<TAB>種類、1 行目は見出し) に加える。候補は、機械的な検査と、2 つのモデルの検出の両方から集める。括弧の対応は機械的に検出できるので、モデルには探させない。

   ```
   python3 tools/text-fixes/scripts/check.py scan -o 候補.tsv
   python3 tools/text-fixes/scripts/check.py detect --provider strata --words 語.txt
   python3 tools/text-fixes/scripts/check.py detect --provider ollama --words 語.txt
   python3 tools/text-fixes/scripts/check.py compare --detect --words 語.txt   # work/detect.txt
   ```

2. 2 つのモデルで修正案を出させる。1 周目は、`issues.tsv` にあって `fixes.txt` にまだない見出し語が対象。

   ```
   python3 tools/text-fixes/scripts/check.py propose --provider strata -r 1
   python3 tools/text-fixes/scripts/check.py propose --provider ollama -r 1
   ```

3. `python3 tools/text-fixes/scripts/check.py compare -r 1` で `work/fixes-round1.txt` を作り、案を比べる。
4. 判定を「見出し語<TAB>採用<TAB>理由<TAB>説明」の TSV に書き、`python3 tools/text-fixes/scripts/check.py decide -r 1 判定.tsv` で記録する。採用した修正が `fixes.txt` に入る。採用は `一致`、`qwen`、`gemma`、`却下`。
5. 却下したものは、2 周目 (`-r 2`) として 2 から繰り返す。
6. `fixes.txt` を確認し、必要なら直接直す。人が直した修正は、その見出し語を判定し直さない限り、`decide` で書き出し直しても残る。

## 適用

リポジトリの最上位で実行する。`+` の行が `src/` にすでにあるものは適用済みとして扱う。`-` の行とも `+` の行とも一致しないものは適用せずに報告する。適用した後、各行を見出し語の頭文字のファイルに置き、見出し語の UTF-8 のバイト順に並べ直す (`tools/check_quality.py` の検査に合わせるため。見出し語の綴りを直した行は位置が変わる)。

```
python3 tools/text-fixes/scripts/apply.py           # 確認だけ
python3 tools/text-fixes/scripts/apply.py --write   # src/ を書き換える
```

## 品詞

`pos.tsv` は、`src/` の訳語の区分 (` / ` で区切られた部分) ごとの品詞。1 行 1 見出しで、`src/` と同じ順に「見出し語<TAB>区分 1 の品詞<TAB>区分 2 の品詞…」と、区分の数だけ列が続く (可変長)。

```
apple	名
take	他	他	…	自	名	名
```

| 記号 | 品詞 | 記号 | 品詞 |
| :-- | :-- | :-- | :-- |
| 名 | 名詞 | 前 | 前置詞 |
| 代 | 代名詞 | 接 | 接続詞 |
| 形 | 形容詞 | 間 | 間投詞 |
| 副 | 副詞 | 冠 | 冠詞 |
| 他 | 他動詞 | 助 | 助動詞 |
| 自 | 自動詞 | 縮 | 短縮形 (品詞の違う 2 語を縮めたもの) |
| 動 | 動詞 (他・自に分けられないもの) | 接尾 | 接尾辞 |
| U | 不可算名詞 | C | 可算名詞 |
| 固 | 固有名詞 (新設する《固》) | | |

- 2 つの品詞を兼ねる訳語 (「半々の(に)」など) は `形,副` のように `,` でつなぐ。順は上の表の順。
- `-` は品詞を付けない区分 (「=X」だけの参照、訳語が英語だけの区分、成句の訳だけの区分、語源の説明だけの区分など)。
- `?` は決まらなかった区分。
- 略は、`pos.py data` が書き出す途中の記号 (品詞を振り直す区分)。`pos_redo.py` を当てた後の `pos.tsv` には残らない (後述)。
- U・C・固 は名詞を細分したもの (他・自が動詞を細分したものと同じ)。区分の先頭に《U》《C》のあるものは `src/` の順のまま (`U,C`・`C,U`)。《U》《C》のない区分は、`uc_scan.py` で 2 つのローカル LLM の答えが同じだったものを当てた (後述)。ほかの名詞は名。

作り方は `fixes.txt` と同じく、2 つのローカル LLM に区分ごとの品詞を付けさせ、食い違ったものを Claude Opus 5.5 が判定した。どちらの答えも合わないものは理由を添えて出させ直した。機械的に決められるもの (参照・英語だけの区分・変化形など) と、出させ直しても決まらなかったものは、人が決めた方針と値 (以前の作業の記録を含む) によった。Claude Opus 5.5 は品詞の値を作っていない。

品詞を区分ごとに付けるため、1 つの区分に品詞の違う訳語が並ぶものは区分を分けた。その修正が `fixes-pos.txt`。前半は訳語の文字・記号・空白も直すもの (種類は `fixes.txt` と同じ)、後半は区切りだけを直すもの (品詞の混在、他自の混在など)。

`fixes-pos.txt` は、タグの記法の統一 (本家の #84) の後の `src/` に合わせてある。統一で記法が変わった 66 行は、`-` の行と `+` の行に同じ変換を当てた。`{副}` を除くだけだった capitally の 1 行は、統一で `《副》` になったタグを残すので外した。

`pos.py data` が書き出す `pos.tsv` は、統一より前の `src/` (d4b521e に `fixes-pos.txt` を当てたもの) に対する記録である。統一の後の `src/` に `fixes-pos.txt` を当てたものとは、区分の数が necessity (統一で 2 区分が 3 区分になった) を除いて一致する。品詞は、`tags.tsv` の分類に合わせて付け直す。

`pos_tags.py` は、`pos.py data` が書き出した `pos.tsv` を、今の `src/` の区分の先頭にあるタグに合わせて直す。
- 区分の数: 統一で区分が分かれた necessity と、`fixes-pos.txt` で注記だけの区分を前の区分に統合した review は、元の区分の値を写す。
- 品詞のタグ: 区分の先頭にあるものは、そのまま採る。ただし《動》は、他・自に分けられる区分では他・自のままにし、`src/` に入れるときに《動》を除く。
- 《U》《C》: 名と `-` の区分を U・C にする。先頭の (…) の直後にあるもの (「(またAleutian)《C》…」) も同じ。
- 略: 略語は、意味を示す区分には品詞を付け、元の語を参照させるだけの区分 (英語の展開だけ) には付けない。前の作業で略 (展開が文、または 1 つの品詞に当たらない句) とした区分のうち、元素記号と州名は名にする。残りは品詞を調べ直す。
- 縮と冠: 縮のうち助動詞・be・do+not (見出しが n't で終わるもの) は助、O' (of の短縮) は前にする。the の、用法の注記 (《…に付けて》など) だけの区分は冠にする。
- `-` の区分: 元素記号は名にする。注記だけの区分で注記が品詞を示すもの (《関係代名詞》《疑問副詞》など) は、その品詞にする。`=X` の参照は参照先の品詞を継がない。
- 不定詞: 不定詞に付く to の用法の区分 (《名詞的用法》《独立用法》など) には品詞を付けず `-` にする。
- 名詞でない区分の《U》《C》と、名詞の区分の《動》 (9 区分) は、タグの誤りとして値を残す。

```
python3 tools/text-fixes/scripts/pos.py data      # pos.tsv を書き出す
python3 tools/text-fixes/scripts/apply.py --fixes tools/text-fixes/fixes-pos.txt --write
python3 tools/text-fixes/scripts/pos_tags.py --write   # pos.tsv を今の src/ のタグに合わせる
```

`pos_redo.py` は、`pos_tags.py` の規則で決まらない区分の品詞を、2 つのローカル LLM に付けさせる。対象は次の区分。
- 略の区分
- `-` のうち、訳語が《…》の注記だけの区分
- `-` のうち、《複合語を作って》などの語の要素の区分
- `-` のうち、意味を示している区分

`pos.py` と同じく、Claude Opus 5.5 がモデルの答えから選び、どちらも合わなければ理由を添えて出させ直す。出させ直しても合わないものと答えが得られないものは人が決めた ('s の所有格は接尾、不定詞に付く to の独立用法は `-` など)。採否の記録は `work/redo/` に置き、リポジトリには含めない。

```
python3 tools/text-fixes/scripts/pos_redo.py list                       # 対象の区分
python3 tools/text-fixes/scripts/pos_redo.py tag --provider strata
python3 tools/text-fixes/scripts/pos_redo.py tag --provider ollama
python3 tools/text-fixes/scripts/pos_redo.py compare                    # work/redo/compare.tsv
python3 tools/text-fixes/scripts/pos_redo.py decide < 判定.tsv          # 見出し語<TAB>区分番号<TAB>採用<TAB>理由
python3 tools/text-fixes/scripts/pos_redo.py apply --write              # pos.tsv に当てる (pos_tags.py の後)
```

`uc_scan.py` は、`pos.tsv` の値が 名 の区分 (《U》《C》の付いていない名詞の区分、約 38,000) について、2 つのローカル LLM に U・C・U,C・C,U・固 (固有名詞。新設する《固》の候補で、作者が不要とすれば機械的に戻せる)・`-` (どれでもないもの) のどれかを答えさせる。可算・不可算は訳語の文には書かれていないので、見出し語のその意味での英語の使い方で判定させる。見出しごとにすべての区分を見せ、「対象:」の行で判定する区分を示す。`compare` は答えの一致 (同・順が違う・片方が -・片方が 固・一部が同じ・違う) を出す。何を採るかは人が決め、`decide` で work/ucscan/decisions.tsv に記録して、`apply` で `pos.tsv` の 名 を書き換える (`pos_tags.py` と `pos_redo.py apply` の後。名 の区分だけを書き換えるので、何度当てても同じ)。`pos_tags.py` は、《名》のタグのある区分でも U・C・U,C・C,U・固 を 名 に戻さない。

今回は、2 つの答えが同じ区分 (30,674) のうち `-` (54。品詞を pos 側で見直す候補として保留) を除く 30,620 を採った (C 20,272・U 6,426・固 2,075・U,C 1,173・C,U 674)。順が違う (955)・一部が同じ (5,462)・違う (618)・片方が 固 (389)・片方が - (232) は採っていない。

```
python3 tools/text-fixes/scripts/uc_scan.py tag --provider strata
python3 tools/text-fixes/scripts/uc_scan.py tag --provider ollama
python3 tools/text-fixes/scripts/uc_scan.py compare                     # work/ucscan/compare.tsv
python3 tools/text-fixes/scripts/uc_scan.py decide < 判定.tsv           # 見出し語<TAB>区分番号<TAB>採用<TAB>理由
python3 tools/text-fixes/scripts/uc_scan.py apply --write               # pos.tsv に当てる
```

## 品詞以外のタグ

`tags.tsv` の品詞以外のタグ (地域・使用域・注意・専門分野・略) は、品詞とは別の段階で扱う。

- `tags_survey.py` は、タグの使われ方 (位置、旧表記の残り、登録されていないラベル、《略》《U》《C》《差別表現》の付き方) を数える。`-o` で項目ごとの一覧を書き出す。
- 機械的に導き出せる修正は `tags_fix.py` の規則で行い、LLM の調査や人の目視で決めたものだけをデータファイルに記録する。`src/` の書き換えには作者の承認が要るので、`tags_fix.py --write` は承認の後に使う。省略時は変わる行の一覧と規則ごとの集計を出すので、自動で処理する修正の記録として作者に確かめる。
- `tags_fix.py` の規則: 組み合わせのラベルの分割 (`tag-combined.tsv` のとおり)、別の書き方のラベル (〔俗〕〈米〉《英語》《略式》(古風) など) と (法律用語で) を書いてある位置のまま登録されたタグに直すこと、区分の末尾のタグ (「重大なこと《話》」「キャンプ場《C》」) を先頭に移すこと、略語らしい見出し語 (末尾がピリオド、または大文字だけ) で訳語が英語の展開だけの区分に《略》を入れること、`tag.tsv` のタグを区分の先頭に入れること。
- `tag-combined.tsv` は、組み合わせのラベルと分けた形の記録。元のラベルと、分けたタグを `,` でつないだものをタブで区切る (`米・英話<TAB>米,英,話`)。「おもに」などの付くものは載せない。《詩》《方言》は登録されていないが単独でも使われているので、含むもの (《古・詩》《米方言》など) も分ける。
- `tag.tsv` は、LLM の調査や人の判断で区分に付けると決めたタグ (《差別表現》と、略語らしくない見出し語の《略》)。見出し語に続けて、区分ごとのタグを `,` でつないで (なければ `-`) タブで区切って並べる。タグを付ける区分のある見出しだけを載せる。
- 区分の末尾の《U》《C》は、`pos_tags.py` も `pos.tsv` の値に読む (「;」を含む区分、英字の後のものは除く)。
- `tags_scan.py` は、機械的な規則で拾えない付け漏れの候補を、2 つのローカル LLM に `src/` の全体から探させる。区分の訳語の文が手がかりを示すものだけを答えさせ、見出し語の知識だけによる判断は求めない。《U》《C》は対象にしない。候補の多くは題材の説明 ((英国の)・(昔の) など) なので、候補から選んだ区分は `tag.tsv` に入れ、文面の修正は `tags_fix.py` に規則を足す。`compare` は、`tags_fix.py` の規則と `tag.tsv` を当てた後にすでにあるタグを除く。

```
python3 tools/text-fixes/scripts/tags_survey.py -o tools/text-fixes/work/tags
python3 tools/text-fixes/scripts/tags_fix.py           # 変わる行の一覧と集計
python3 tools/text-fixes/scripts/tags_fix.py --write   # 作者の承認の後
python3 tools/text-fixes/scripts/tags_scan.py tag --provider strata
python3 tools/text-fixes/scripts/tags_scan.py tag --provider ollama
python3 tools/text-fixes/scripts/tags_scan.py compare          # work/tagscan/compare.tsv
```
