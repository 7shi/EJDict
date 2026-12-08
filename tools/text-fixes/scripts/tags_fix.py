"""tags.tsv の品詞以外のタグを src/ に入れて整える (標準ライブラリのみ)。

機械的に導き出せる修正はこのスクリプトの規則で行い、LLM の調査や人の目視で決めたものだけを
データファイルに記録する。src/ の書き換えには作者の承認が要るので、--write は承認の後に使う。
何度当てても結果は変わらない (すでに当たっている区分は変えない)。区分の数と、訳語の文は変えない。

  tag-combined.tsv  組み合わせのラベルと分けた形。元のラベルと、分けたタグを「,」でつないだものを
                    タブで区切る (「米・英話<TAB>米,英,話」)。自動で処理する置き換えの記録として作者に確かめる
  tag.tsv           LLM の調査や人の判断で、区分に付けると決めたタグ (形式は pos.tsv と同じ)。見出し語に
                    続けて、区分ごとのタグを「,」でつないで (なければ `-`) タブで区切って並べる。
                    タグを付ける区分のある見出しだけを載せる

規則 (区分ごとに、この順に当てる):

  1. 組み合わせのラベル: タグを 2 つ以上つないだラベル (《米話》《古・文》など) を、tag-combined.tsv の
     組み合わせのとおり、書いてある位置のまま分ける (《米》《話》)。「おもに」「時に」などの付くもの
     (《おもに英》) は意味が変わるので載せない
  2. 別の書き方: tags.tsv の旧表記にない書き方 (〔俗〕〈米〉(英話)《英語》《略式》(古風) など、VARIANTS) を、
     書いてある位置のまま登録されたタグに直す。《略式》は《話》、古風・古語は《古》 (人の判断 2026-12-08)
  3. 法: 「(法律用語で)」「(法律用語)」を、書いてある位置のまま《法》に直す
  4. 後ろのタグ: タグは区分の先頭に付けるので、区分の末尾に付いた登録されたタグ (「重大なこと《話》」) を
     先頭に移す。区分全体に付くとみなせないもの (pos_tags.trailing_tags の条件) と、《U》《C》が名詞でない
     区分に付いているもの (タグの誤り) は扱わない
  5. 略: 見出し語が略語らしく (ABBR_WORD: 末尾がピリオド、または大文字 2 字以上だけ)、訳語が英語の展開だけ
     (日本語を含まず、「=」で始まらない) の区分の先頭に《略》を入れる。略語らしくない見出し語 (arith・cert
     など) の区分は tag.tsv に載せる
  6. tag.tsv: 載っているタグのうち、区分の先頭にないものを先頭に入れる

リポジトリの最上位で実行する:
  python3 tools/text-fixes/scripts/tags_fix.py           # 変わる行の一覧と規則ごとの集計
  python3 tools/text-fixes/scripts/tags_fix.py --write   # src/ を書き換える (作者の承認の後)
"""

import argparse
import collections
import os
import re
import sys

from common import HERE, LETTERS, SEP, SRC, split_senses
from pos_tags import COUNT_TAGS, LABEL_TAGS, POS_PATH, lead_tags, read_pos, trailing_tags
from tags_survey import ABBR_WORD

TAG_PATH = os.path.join(HERE, "tag.tsv")
COMBINED_PATH = os.path.join(HERE, "tag-combined.tsv")
RULES = ("組み合わせのラベル", "別の書き方", "法", "後ろのタグ", "略", "tag.tsv")

# 別の書き方のラベル → 登録されたタグ (書いてある位置のまま直す)
VARIANTS = {
    "〔俗〕": "《俗》", "〔話〕": "《話》", "〔古〕": "《古》", "〔米〕": "《米》", "〔英〕": "《英》",
    "〔米話〕": "《米》《話》", "〔米俗〕": "《米》《俗》",
    "〈米〉": "《米》", "〈米俗〉": "《米》《俗》", "〈話〉": "《話》", "〈略〉": "《略》",
    "(英俗)": "《英》《俗》", "(英話)": "《英》《話》",
    "《英語》": "《英》", "《米語》": "《米》", "《おもに米語》": "《おもに米》",
    "《現在まれ》": "《まれ》", "(まれ)": "《まれ》",
    "《略式》": "《話》", "《英略式》": "《英》《話》", "《略式・古》": "《話》《古》", "《略式・米》": "《話》《米》",
    "(古風)": "《古》", "《古風》": "《古》", "(古語)": "《古》", "(古)": "《古》", "[古]": "《古》",
    "(古語・詩)": "《古》《詩》", "(古風・文語)": "《古》《文》", "《文・古風》": "《文》《古》",
}
LAW = {"(法律用語で)": "《法》", "(法律用語)": "《法》"}
# 名詞の区分の値 (末尾の《U》《C》を移してよい区分。固 は uc_scan.py の固有名詞)
NOUN_VALUES = {"名", "U", "C", "U,C", "C,U", "固"}
# 日本語の文字
JAPANESE = re.compile(r"[ぁ-んァ-ヴ一-龥]")


def read_combined(path=COMBINED_PATH):
    """tag-combined.tsv を {《元のラベル》: 分けた形} で返す。"""
    table = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            label, tags = line.rstrip("\n").split("\t")
            table[f"《{label}》"] = "".join(f"《{t}》" for t in tags.split(","))
    return table


def read_tag(path=TAG_PATH):
    if not os.path.exists(path):
        return {}
    return {word: [[] if v == "-" else v.split(",") for v in values] for word, values in read_pos(path)}


def is_abbr_word(word):
    return all(ABBR_WORD.match(w.strip()) for w in word.split(","))


def fix_sense(word, sense, value, recorded, combined, stats):
    """規則を当てた区分を返す。stats に規則ごとの数を足す。"""
    for rule, table in (("組み合わせのラベル", combined), ("別の書き方", VARIANTS), ("法", LAW)):
        for old, new in table.items():
            if old in sense:
                stats[rule] += 1
                sense = sense.replace(old, new)
    add = []
    rest, trail = trailing_tags(sense, COUNT_TAGS + LABEL_TAGS)
    if trail and (value in NOUN_VALUES or not any(t in COUNT_TAGS for t in trail)):
        stats["後ろのタグ"] += 1
        sense, add = rest, trail
    lead = lead_tags(sense)
    if (is_abbr_word(word) and "略" not in lead and "略" not in add and not JAPANESE.search(sense)
            and not sense.lstrip().startswith("=")):
        stats["略"] += 1
        add = ["略"] + add
    missing = [t for t in recorded if t not in lead and t not in add]
    if missing:
        stats["tag.tsv"] += 1
        add = missing + add
    if add:
        sense = "".join(f"《{t}》" for t in add) + sense.lstrip()
    return sense


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--write", action="store_true", help="src/ を書き換える (省略時は一覧と集計だけ)")
    args = parser.parse_args()

    pos = dict(read_pos(POS_PATH))
    tag = read_tag()
    combined = read_combined()
    stats, lines_by_rule, changed = collections.Counter(), collections.Counter(), {}
    for letter in LETTERS:
        path = os.path.join(SRC, f"{letter}.txt")
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        for k, line in enumerate(lines):
            if "\t" not in line:
                continue
            word, meaning = line.split("\t", 1)
            senses = split_senses(meaning)
            if SEP.join(senses) != meaning:
                sys.exit(f"区分に分けて戻すと元に戻らない: {word}")
            values = pos[word]
            recorded = tag.pop(word, None) or [[] for _ in senses]
            if not len(values) == len(recorded) == len(senses):
                sys.exit(f"pos.tsv・tag.tsv と区分の数が合わない: {word}")
            line_stats = collections.Counter()
            new = [fix_sense(word, s, v, r, combined, line_stats) for s, v, r in zip(senses, values, recorded)]
            if new != senses:
                after = f"{word}\t{SEP.join(new)}"
                print(f"- {line}\n+ {after}\n")
                lines[k] = after
                changed[path] = lines
                stats.update(line_stats)
                lines_by_rule[next(r for r in RULES if line_stats[r])] += 1
    if tag:
        sys.exit(f"src/ にない見出し (tag.tsv): {', '.join(list(tag)[:10])}")
    print("変わる区分 (規則ごと):", {r: stats[r] for r in RULES if stats[r]} or "なし")
    print("変わる行 (最初の規則ごと):", {r: lines_by_rule[r] for r in RULES if lines_by_rule[r]} or "なし")
    if args.write:
        for path, lines in changed.items():
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        print(f"src/ を書き換えた ({len(changed)} ファイル)")


if __name__ == "__main__":
    main()
