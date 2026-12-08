"""pos.tsv を今の src/ のタグ (tags.tsv の記法) に合わせて更新する (標準ライブラリのみ)。

pos.py data が書き出した pos.tsv を入力にして、次の順に直す。何度当てても結果は変わらない。

  1. 区分の数: タグの記法の統一 (本家の #84) で区分が分かれた見出しと、後から fixes-pos.txt で
     区分を統合した見出し (SPLITS) は、今の区分ごとに元の区分の値を写す。それ以外で区分の数が
     合わない見出しは止める
  2. 品詞のタグ: 区分の先頭に並ぶ《…》の最初が品詞のタグ (POS_TAGS) なら、その値を採る。
     《動》は、値が他・自・他,自ならそのまま (src/ に入れるときに《動》を除く)、`-` なら 動。
     それ以外の値 (名など) はタグの誤りとして値を残し、報告する
  3. 《U》《C》: 区分の先頭に並ぶ《…》の中の《U》《C》で、値が 名 か `-` の区分を U・C にする。
     両方あるものは src/ の順のまま U,C・C,U とし、《C》《C》のような重なりは 1 つにする。
     値が名詞でない区分はタグの誤りとして値を残し、報告する。先頭に《U》《C》がなく、先頭の (…) の
     直後に《U》《C》がある区分 (「(またAleutian)《C》…」) と、区分の末尾に《U》《C》がある区分
     (「キャンプ場《C》」。trailing_tags の条件に合うもの) も同じに扱う
  4. 略語: 略語は、意味を示す区分には品詞を付け、元の語を参照させるだけの区分 (英語の展開だけ) には
     付けない (人の方針)。値が 略 の区分のうち、展開が名詞と機械的に分かるもの (ABBR_NOUNS) を 名 にする。
     残りの 略 は LLM で品詞を調べる
  5. 縮と冠 (人の方針): 縮のうち見出しが n't で終わるもの (助動詞・be・do+not) は 助、O' (of の短縮) は 前。
     the の、用法の注記 (《…に付けて》など) だけで `-` の区分は 冠
  6. `-` の区分: 元素記号 (「…の化学記号」) は 名 (4 の略と同じ)。注記だけの区分で、注記が
     品詞を示すもの (GRAMMAR_NOTES: 《関係代名詞》など) はその品詞
  7. 不定詞 (人の方針): 不定詞に付く to の用法の区分 (INFINITIVE) には品詞を付けず `-` にする

区分の先頭の《…》だけを見る。区分の途中のタグ (成句の小見出しなど) と《略》は扱わない。
C,c の「《C》《C》《米》(学校の成績の)C」の 2 つ目は成績の文字 (統一より前は〈C〉《C》) なので、
重なりとして 1 つになる。

リポジトリの最上位で実行する:
  python3 tools/text-fixes/scripts/pos_tags.py           # 変わる区分の集計と報告だけ
  python3 tools/text-fixes/scripts/pos_tags.py --write   # pos.tsv を書き換える
"""

import argparse
import collections
import os
import re
import sys

from common import HERE, LETTERS, read_src, split_senses

POS_PATH = os.path.join(HERE, "pos.tsv")

# 品詞のタグ (tags.tsv の「品詞」) と pos.tsv の記号。《接頭》《接尾》は区分の先頭にない
POS_TAGS = {
    "名": "名", "代": "代", "動": "動", "自": "自", "他": "他", "形": "形", "副": "副",
    "前": "前", "接": "接", "間": "間", "助": "助",
}
VERBS = {"他", "自", "他,自", "動"}
NOUN_VALUES = {"名", "-", "固"}
COUNT_TAGS = ("U", "C")
# 名詞の区分の細かい値 (《名》のタグがあっても 名 に戻さない。固 は uc_scan.py の固有名詞)
NOUN_DETAILS = {"U", "C", "U,C", "C,U", "固"}

# 区分の数が変わった見出し: 今の区分ごとの、元の区分の番号
SPLITS = {
    # 統一の前は「…必然,当然のこと・必要品〈C〉…」が 1 区分だった
    "necessity": [0, 0, 1],
    # 注記だけの 8 番目《+of+名》を 7 番目に統合した (人の判断)。7 番目の値を残す
    "review": [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11],
}

# 値が 略 の区分で、展開が名詞と分かる形: 元素記号と州名 (「諸州」などに当たらないよう州の前はカタカナ)
ABBR_NOUNS = re.compile(r"の化学記号|[ァ-ヴー]州")

# 注記だけの区分で品詞を示す注記
GRAMMAR_NOTES = {
    "関係代名詞": "代", "疑問代名詞": "代", "関係副詞": "副", "疑問副詞": "副", "関係形容詞": "形",
}

# 不定詞に付く to の用法を示す、区分の先頭の注記
INFINITIVE = {"名詞的用法", "形容詞的用法", "副詞的用法", "独立用法", "文全体を修飾する慣用語句"}

# 区分の訳語が《…》の注記だけか
NOTE_ONLY = re.compile(r"(\s*《[^《》]*》)+\s*")

LEAD = re.compile(r"\s*《([^《》]*)》")

# 区分の先頭のタグの並びと (…) の後に続くタグの並びの位置
AFTER_PAREN = re.compile(r"(\s*《[^《》]*》)*\s*\([^()]*\)")


# 品詞以外の登録されたタグ (tags.tsv。《U》《C》を除く)
LABEL_TAGS = ("米", "英", "俗", "話", "文", "古", "まれ", "差別表現", "法", "略")

TRAIL = re.compile(r"\s*《([^《》]*)》\s*$")


def trailing_tags(sense, allowed):
    """区分の末尾に並ぶタグのうち allowed に入るものを除いて (残りの文, タグのリスト) を返す。

    区分全体に付くとみなせるものだけを扱い、ほかは (sense, []) を返す。残りの文が「;」を含むもの
    (「移植術《C》; 移植《U》」)、英字で終わるもの (「=etiology 《米》」のように前の英語に付く)、
    タグだけのものは扱わない。
    """
    tags, rest = [], sense
    while (m := TRAIL.search(rest)) and m[1] in allowed:
        tags.insert(0, m[1])
        rest = rest[:m.start()]
    body = rest.strip()
    if (not tags or not body or NOTE_ONLY.fullmatch(rest) or re.search(r"[;；]", rest)
            or re.search(r"[A-Za-z]$", body)):
        return sense, []
    return rest, tags


def lead_tags(sense):
    """区分の先頭に並ぶ《…》の中身のリスト。"""
    tags, i = [], 0
    while (m := LEAD.match(sense, i)):
        tags.append(m[1])
        i = m.end()
    return tags


def count_value(tags):
    """先頭のタグの《U》《C》を src/ の順に、重なりを除いて「,」でつなぐ。なければ None。"""
    seen = []
    for t in tags:
        if t in COUNT_TAGS and t not in seen:
            seen.append(t)
    return ",".join(seen) or None


def read_pos(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            fields = line.rstrip("\n").split("\t")
            rows.append((fields[0], fields[1:]))
    return rows


def update(word, senses, values, stats, report):
    if len(senses) != len(values):
        if word not in SPLITS or len(SPLITS[word]) != len(senses):
            sys.exit(f"区分の数が合わない: {word} (src/ {len(senses)}、pos.tsv {len(values)})")
        values = [values[i] for i in SPLITS[word]]
        stats["区分の数"] += 1
    result = []
    for i, (sense, value) in enumerate(zip(senses, values)):
        tags = lead_tags(sense)
        new = value
        if tags and tags[0] in POS_TAGS:
            tag = POS_TAGS[tags[0]]
            if tag == "動":
                if value in VERBS:
                    pass
                elif value == "-":
                    new = "動"
                else:
                    report.append((word, i, "《動》", value, sense))
            elif value != tag and not (tag == "名" and value in NOUN_DETAILS):
                new = tag
        count = count_value(tags)
        if not count and (m := AFTER_PAREN.match(sense)):
            count = count_value(lead_tags(sense[m.end():]))
        if not count:
            count = count_value(trailing_tags(sense, COUNT_TAGS + LABEL_TAGS)[1])
        if count:
            if new in NOUN_VALUES:
                new = count
            elif new not in ("U", "C", "U,C", "C,U"):
                report.append((word, i, f"《{'》《'.join(count.split(','))}》", new, sense))
        if new == "略" and ABBR_NOUNS.search(sense):
            new = "名"
        if new == "縮" and word.endswith("n't"):
            new = "助"
        elif new == "縮" and word == "O'":
            new = "前"
        elif new == "-" and word == "the" and NOTE_ONLY.fullmatch(sense):
            new = "冠"
        elif new == "-" and "の化学記号" in sense:
            new = "名"
        elif new == "-" and NOTE_ONLY.fullmatch(sense):
            notes = [GRAMMAR_NOTES[t] for t in tags if t in GRAMMAR_NOTES]
            if len(set(notes)) == 1:
                new = notes[0]
        if word == "to" and tags and tags[0] in INFINITIVE:
            new = "-"
        if new != value:
            stats[(value, new)] += 1
        result.append(new)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--pos", default=POS_PATH, help="入力の pos.tsv (既定: tools/text-fixes/pos.tsv)")
    parser.add_argument("-o", "--output", help="書き出すファイル (既定: 入力と同じ)")
    parser.add_argument("--write", action="store_true", help="書き出す (省略時は集計と報告だけ)")
    args = parser.parse_args()

    pos = dict(read_pos(args.pos))
    stats, report, out = collections.Counter(), [], []
    for letter in LETTERS:
        for _, word, meaning in read_src(letter):
            if word not in pos:
                sys.exit(f"pos.tsv にない見出し: {word}")
            values = update(word, split_senses(meaning), pos.pop(word), stats, report)
            out.append("\t".join([word] + values))
    if pos:
        sys.exit(f"src/ にない見出し: {', '.join(list(pos)[:10])}")

    print("変わる区分 (前 → 後):")
    for key, n in sorted(stats.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        label = key if isinstance(key, str) else f"{key[0]} → {key[1]}"
        print(f"  {label}\t{n}")
    print(f"タグと値が合わない区分 (値を残す): {len(report)}")
    for word, i, tag, value, sense in report:
        print(f"  {word}\t{i + 1}\t{tag}\t{value}\t{sense}")

    if args.write:
        path = args.output or args.pos
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        print(f"書き出した: {path}")


if __name__ == "__main__":
    main()
