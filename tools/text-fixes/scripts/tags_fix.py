"""tags.tsv の品詞以外のタグを、区分ごとのデータ tag.tsv と文面の修正 fixes-tag.txt で扱う (標準ライブラリのみ)。

src/ の書き換えには作者の承認が要るので、src/ は直接変えない。

  tag.tsv        区分ごとの品詞以外のタグ (pos.tsv と同じ形式)。見出し語に続けて、区分ごとのタグを
                 「,」でつないで (なければ `-`) タブで区切って並べる。どの区分にどのタグを付けるかは
                 このファイルに記録し、スクリプトには持たない。
  fixes-tag.txt  タグの文面の修正 (形式は fixes.txt と同じ)。タグを足す修正は含まない。
  tag-combined.tsv  組み合わせのラベルと分けた形。元のラベルと、分けたタグを「,」でつないだものを
                 タブで区切る (「米・英話<TAB>米,英,話」)。置き換えの記録として作者に確かめる。

文面の修正 (fixes-tag.txt) の規則。区分の数は変えない。1 行に複数の規則が当たるものは、最初の規則の節に置く。

  1. 組み合わせのラベル: タグを 2 つ以上つないだラベル (《米話》《古・文》など) を、tag-combined.tsv の
     組み合わせのとおり書いてある位置のまま分ける (《米》《話》)。「おもに」「時に」などの付くもの (《おもに英》) は
     意味が変わるので載せない
  2. 別の書き方: tags.tsv の旧表記にない書き方 (〔俗〕〈米〉(英話)《英語》《略式》(古風) など、VARIANTS) を、
     書いてある位置のまま登録されたタグに直す。《略式》は《話》、古風・古語は《古》 (人の判断 2026-12-08)
  3. 《法》: 「(法律用語で)」「(法律用語)」を、書いてある位置のまま《法》に直す
  4. 後ろのタグ: タグは区分の先頭に付けるので、区分の末尾に付いた登録されたタグ (「重大なこと《話》」) を
     消す。消したタグは tag.tsv (《U》《C》は pos.tsv。pos_tags.py が読む) に入れる。区分全体に付くと
     みなせないもの (pos_tags.trailing_tags の条件) と、《U》《C》が名詞でない区分に付いているもの
     (タグの誤り) は扱わない

サブコマンド (リポジトリの最上位で python3 tools/text-fixes/scripts/tags_fix.py <サブコマンド> ...):
  fixes [--write]  文面の修正の一覧と集計。--write で fixes-tag.txt に書き出す
  sync [--write]   tag.tsv を src/ に合わせる。文面の修正を当てた後の区分の先頭のタグと、4 で消すタグを
                   足す (記録にあるタグは残す)。--write で書き出す
  apply [--write]  tag.tsv のタグのうち、区分の先頭にないものを先頭に足す。fixes-tag.txt を当てた後の
                   src/ にだけ使える。--write で src/ を書き換える (作者の承認の後)

承認の後の手順:
  python3 tools/text-fixes/scripts/apply.py --fixes tools/text-fixes/fixes-tag.txt --write
  python3 tools/text-fixes/scripts/tags_fix.py apply --write
"""

import argparse
import collections
import os
import sys

from common import HERE, LETTERS, SEP, SRC, split_senses
from pos_tags import COUNT_TAGS, LABEL_TAGS, POS_PATH, lead_tags, read_pos, trailing_tags

TAG_PATH = os.path.join(HERE, "tag.tsv")
FIXES_TAG = os.path.join(HERE, "fixes-tag.txt")
FIXES_TAG_HEADER = ("# 品詞以外のタグの文面の修正。tags_fix.py fixes --write が書き出す。"
                    "作者の承認の後に apply.py --fixes で当てる。形式は README.md を参照")
# 節の順 (規則の番号の順)
RULES = ("組み合わせのラベル", "別の書き方", "法", "後ろのタグ")

COMBINED_PATH = os.path.join(HERE, "tag-combined.tsv")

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
# 名詞の区分の値 (末尾の《U》《C》を消してよい区分)
NOUN_VALUES = {"名", "U", "C", "U,C", "C,U"}
LAW = {"(法律用語で)": "《法》", "(法律用語)": "《法》"}


def read_combined(path=COMBINED_PATH):
    """tag-combined.tsv を {《元のラベル》: 分けた形} で返す。"""
    table = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            label, tags = line.rstrip("\n").split("\t")
            table[f"《{label}》"] = "".join(f"《{t}》" for t in tags.split(","))
    return table


COMBINED = read_combined()


def fix_sense(sense, value, stats):
    """文面の修正を当てた区分と、末尾から消したタグのリストを返す。stats に規則ごとの数を足す。"""
    for old, tags in COMBINED.items():
        if old in sense:
            stats["組み合わせのラベル"] += 1
            sense = sense.replace(old, tags)
    for rule, table in (("別の書き方", VARIANTS), ("法", LAW)):
        for old, tag in table.items():
            if old in sense:
                stats[rule] += 1
                sense = sense.replace(old, tag)
    rest, trail = trailing_tags(sense, COUNT_TAGS + LABEL_TAGS)
    if trail and (value in NOUN_VALUES or not any(t in COUNT_TAGS for t in trail)):
        stats["後ろのタグ"] += 1
        return rest, trail
    return sense, []


def read_tag(path=TAG_PATH):
    if not os.path.exists(path):
        return {}
    return {word: [[] if v == "-" else v.split(",") for v in values] for word, values in read_pos(path)}


def write_tag(rows, path=TAG_PATH):
    with open(path, "w", encoding="utf-8") as f:
        for word, values in rows:
            f.write("\t".join([word] + [",".join(v) or "-" for v in values]) + "\n")


def each_line(pos):
    """src/ の行ごとに (文字, 行番号, 行, 見出し語, 区分, 修正後の区分, 消したタグ, 規則) を返す。"""
    for letter in LETTERS:
        with open(os.path.join(SRC, f"{letter}.txt"), encoding="utf-8") as f:
            lines = f.read().split("\n")
        for k, line in enumerate(lines):
            if "\t" not in line:
                continue
            word, meaning = line.split("\t", 1)
            senses = split_senses(meaning)
            if SEP.join(senses) != meaning:
                sys.exit(f"区分に分けて戻すと元に戻らない: {word}")
            values = pos[word]
            if len(values) != len(senses):
                sys.exit(f"pos.tsv と区分の数が合わない: {word}")
            stats = collections.Counter()
            fixed = [fix_sense(s, v, stats) for s, v in zip(senses, values)]
            rule = next((r for r in RULES if stats[r]), None)
            yield letter, k, lines, word, senses, [s for s, _ in fixed], [t for _, t in fixed], rule


def fixes_main(args):
    pos = dict(read_pos(POS_PATH))
    entries, stats = collections.defaultdict(list), collections.Counter()
    for _, k, lines, word, senses, fixed, trails, rule in each_line(pos):
        if fixed != senses:
            after = f"{word}\t{SEP.join(fixed)}"
            entries[rule].append((lines[k], after))
            stats[rule] += 1
            print(f"- {lines[k]}\n+ {after}\n")
    print("変わる行 (最初の規則ごと):", dict(stats) or "なし")
    if args.write:
        out = [FIXES_TAG_HEADER]
        for rule in RULES:
            if entries[rule]:
                out += ["", f"## {rule}"]
                for a, b in entries[rule]:
                    out += ["", f"- {a}", f"+ {b}"]
        with open(FIXES_TAG, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        print(f"書き出した: {FIXES_TAG} ({sum(map(len, entries.values()))} 行)")


def sync_main(args):
    pos = dict(read_pos(POS_PATH))
    tag = read_tag()
    rows, stats = [], collections.Counter()
    for _, _, _, word, senses, fixed, trails, _ in each_line(pos):
        values = tag.pop(word, None) or [[] for _ in senses]
        if len(values) != len(senses):
            sys.exit(f"tag.tsv と区分の数が合わない: {word}")
        new = []
        for sense, trail, value in zip(fixed, trails, values):
            value = list(value)
            for t in [t for t in trail if t in LABEL_TAGS] + [t for t in lead_tags(sense) if t in LABEL_TAGS]:
                if t not in value:
                    value.append(t)
                    stats[t] += 1
            new.append(value)
        rows.append((word, new))
    if tag:
        sys.exit(f"src/ にない見出し: {', '.join(list(tag)[:10])}")
    print("足すタグ:", dict(stats) or "なし")
    print("タグのある区分:", collections.Counter(t for _, vs in rows for v in vs for t in v))
    if args.write:
        write_tag(rows)
        print(f"書き出した: {TAG_PATH}")


def apply_main(args):
    pos = dict(read_pos(POS_PATH))
    tag = read_tag()
    if not tag:
        sys.exit(f"{TAG_PATH} がない")
    stats, changed = collections.Counter(), {}
    for letter, k, lines, word, senses, fixed, _, _ in each_line(pos):
        if fixed != senses:
            sys.exit(f"fixes-tag.txt が当たっていない: {word} (先に apply.py --fixes で当てる)")
        values = tag[word]
        if len(values) != len(senses):
            sys.exit(f"tag.tsv と区分の数が合わない: {word}")
        new = []
        for sense, value in zip(senses, values):
            lead = lead_tags(sense)
            add = [t for t in value if t not in lead]
            for t in add:
                stats[t] += 1
            new.append("".join(f"《{t}》" for t in add) + (sense.lstrip() if add else sense))
        if new != senses:
            lines[k] = f"{word}\t{SEP.join(new)}"
            changed[letter] = lines
    print("足すタグ:", dict(stats) or "なし")
    if args.write:
        for letter, lines in changed.items():
            with open(os.path.join(SRC, f"{letter}.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        print(f"src/ を書き換えた ({len(changed)} ファイル)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, help in (("fixes", fixes_main, "fixes-tag.txt に書き出す"),
                             ("sync", sync_main, "tag.tsv を書き出す"),
                             ("apply", apply_main, "src/ を書き換える (作者の承認の後)")):
        p = sub.add_parser(name)
        p.add_argument("--write", action="store_true", help=f"{help} (省略時は集計だけ)")
        p.set_defaults(func=func)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
