"""tags.tsv の品詞以外のタグを、人の決めた規則で src/ に入れる (標準ライブラリのみ)。

規則ごとに変わる区分を数え、--write で src/ を書き換える。何度当てても結果は変わらない
(すでに当たっている区分は変えない)。区分の数と、訳語の文は変えない。

  1. 《差別表現》: 人が決めた区分 (DISCRIM) の先頭に入れる。差別的と訳語の文で示す区分と、
     民族・人種を指す語に侮蔑のラベル (《禁句》《軽蔑》など) が付いた区分
  2. 組み合わせのラベル: 登録されたタグを 2 つ以上つないだラベル (《米話》《古・文》など) を、
     src/ の順のまま登録されたタグに分ける (《米》《話》)。「おもに」「時に」などの付くもの (《おもに英》) は
     意味が変わるので分けない。《米・英話》は《米》《英》《話》か《米》《英話》か分からないので分けない
  3. 《略》: 見出し語が略語らしく (ABBR_WORD: 末尾がピリオド、または大文字 2 字以上だけ)、訳語が英語の
     展開だけ (日本語を含まず、「=」で始まらない) の区分の先頭に入れる。「=」で始まるもの (=AA など、
     ほかの略形への参照を含む) と、日本語を含む区分、略語らしくない見出し語は扱わない

リポジトリの最上位で実行する:
  python3 tools/text-fixes/scripts/tags_fix.py           # 変わる区分の一覧と集計だけ
  python3 tools/text-fixes/scripts/tags_fix.py --write   # src/ を書き換える
"""

import argparse
import collections
import os
import re
import sys

from common import LETTERS, SEP, SRC, split_senses
from tags_survey import ABBR_WORD

# 《差別表現》を入れる区分 (見出し語, 1 から数えた区分の番号)。人の判断 (2026-12-07)
DISCRIM = {
    # 差別的と訳語の文で示す区分
    ("Chink", 1), ("coon", 2), ("dago", 1), ("dike,dyke", 4), ("kike", 1),
    ("mental retardation", 1), ("nigger", 1), ("quadroon", 1), ("retardate", 1),
    ("Siamese", 2), ("squaw", 1), ("white slavery", 1),
    # 民族・人種を指す語に侮蔑のラベルが付いた区分
    ("wog", 1), ("wop", 1), ("Frog,Froggy", 2), ("redskin", 1), ("half-breed", 1),
}

# 組み合わせのラベル: 登録されたタグ (使用域・地域) を 2 つ以上、「・」を挟んでまたは続けて書いたもの
LABEL = r"(?:米|英|俗|話|文|古|まれ)"
COMBINED = re.compile(rf"《({LABEL}(?:・?{LABEL})+)》")
COMBINED_KEEP = {"米・英話"}

# 日本語の文字
JAPANESE = re.compile(r"[ぁ-んァ-ヴ一-龥]")


def is_abbr_word(word):
    return all(ABBR_WORD.match(w.strip()) for w in word.split(","))


def split_combined(m):
    if m[1] in COMBINED_KEEP:
        return m[0]
    return "".join(f"《{t}》" for t in re.findall(LABEL, m[1]))


def fix_sense(word, i, sense, stats):
    if (word, i) in DISCRIM and "《差別表現》" not in sense:
        stats["差別表現"] += 1
        sense = "《差別表現》" + sense
    new = COMBINED.sub(split_combined, sense)
    if new != sense:
        stats["組み合わせのラベル"] += 1
        sense = new
    if (is_abbr_word(word) and not JAPANESE.search(sense) and not sense.lstrip().startswith("=")
            and "《略》" not in sense):
        stats["略"] += 1
        sense = "《略》" + sense.lstrip()
    return sense


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--write", action="store_true", help="src/ を書き換える (省略時は一覧と集計だけ)")
    args = parser.parse_args()

    stats = collections.Counter()
    seen = set()
    for letter in LETTERS:
        path = os.path.join(SRC, f"{letter}.txt")
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        changed = False
        for k, line in enumerate(lines):
            if "\t" not in line:
                continue
            word, meaning = line.split("\t", 1)
            senses = split_senses(meaning)
            if SEP.join(senses) != meaning:
                sys.exit(f"区分に分けて戻すと元に戻らない: {word}")
            new = [fix_sense(word, i, s, stats) for i, s in enumerate(senses, 1)]
            for i in range(1, len(senses) + 1):
                if (word, i) in DISCRIM:
                    seen.add((word, i))
            if new != senses:
                lines[k] = f"{word}\t{SEP.join(new)}"
                changed = True
                print(f"- {line}\n+ {lines[k]}\n")
        if changed and args.write:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
    missing = DISCRIM - seen
    if missing:
        sys.exit(f"src/ にない区分: {sorted(missing)}")
    print("変わる区分:", dict(stats) or "なし")
    if args.write:
        print("src/ を書き換えた")


if __name__ == "__main__":
    main()
