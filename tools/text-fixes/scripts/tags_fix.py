"""tags.tsv の品詞以外のタグを、人の決めた規則で直す修正を fixes-tag.txt に書き出す (標準ライブラリのみ)。

src/ の書き換えには作者の承認が要るので、src/ は直接変えない。規則ごとに変わる区分を数え、--write で
修正を fixes-tag.txt (形式は fixes.txt と同じ) に書き出す。承認を得てから apply.py --fixes で src/ に
当てる。当てた後の src/ に実行しても変わる区分はない (すでに当たっている区分は変えない)。
区分の数と、訳語の文は変えない。1 行に複数の規則が当たるものは、最初の規則の節に置く。

  1. 《差別表現》: 人が決めた区分 (DISCRIM) の先頭に入れる。差別的と訳語の文で示す区分と、
     民族・人種を指す語に侮蔑のラベル (《禁句》《軽蔑》など) が付いた区分
  2. 組み合わせのラベル: 登録されたタグを 2 つ以上つないだラベル (《米話》《古・文》など) を、
     src/ の順のまま登録されたタグに分ける (《米》《話》)。「おもに」「時に」などの付くもの (《おもに英》) は
     意味が変わるので分けない。《米・英話》は《米》《英》《話》か《米》《英話》か分からないので分けない
  3. 《略》: 見出し語が略語らしく (ABBR_WORD: 末尾がピリオド、または大文字 2 字以上だけ)、訳語が英語の
     展開だけ (日本語を含まず、「=」で始まらない) の区分の先頭に入れる。「=」で始まるもの (=AA など、
     ほかの略形への参照を含む) と、日本語を含む区分は扱わない。略語らしくない見出し語 (arith・cert など) は、
     tags_scan.py の候補から人が確かめた区分 (ABBR_EXTRA) だけ入れる
  4. 別の書き方のラベル: tags.tsv の旧表記にない書き方 (〔俗〕〈米〉(英話)《英語》《略式》(古風) など、
     VARIANTS) を、書いてある位置のまま登録されたタグに直す。tags_scan.py の調査で見つけたもの。
     《略式》は《話》、古風・古語は《古》にする (人の判断 2026-12-08)
  5. 《法》: 「(法律用語で)」「(法律用語)」を、書いてある位置のまま《法》に直す

リポジトリの最上位で実行する:
  python3 tools/text-fixes/scripts/tags_fix.py           # 変わる区分の一覧と集計だけ
  python3 tools/text-fixes/scripts/tags_fix.py --write   # fixes-tag.txt に書き出す
  python3 tools/text-fixes/scripts/apply.py --fixes tools/text-fixes/fixes-tag.txt --write   # 承認の後
"""

import argparse
import collections
import os
import re
import sys

from common import HERE, LETTERS, SEP, SRC, split_senses
from tags_survey import ABBR_WORD

# 《差別表現》を入れる区分 (見出し語, 1 から数えた区分の番号)。人の判断 (2026-12-07)
DISCRIM = {
    # 差別的と訳語の文で示す区分
    ("Chink", 1), ("coon", 2), ("dago", 1), ("dike,dyke", 4), ("kike", 1),
    ("mental retardation", 1), ("nigger", 1), ("quadroon", 1), ("retardate", 1),
    ("Siamese", 2), ("squaw", 1), ("white slavery", 1),
    # 民族・人種を指す語に侮蔑のラベルが付いた区分
    ("wog", 1), ("wop", 1), ("Frog,Froggy", 2), ("redskin", 1), ("half-breed", 1),
    # 同じ基準で tags_scan.py の候補から (2026-12-08)
    ("greaser", 2), ("kraut", 2), ("mick", 1), ("mongrel", 2),
}

# 《略》を入れる、略語らしくない見出し語の区分 (訳語が英語の展開だけ)。tags_scan.py の候補を人が確かめたもの
ABBR_EXTRA = {
    'A,a,an': (2,), 'addn.,addnl': (1,), 'arith': (1, 2), 'b and b': (1,), 'bbl': (1,),
    'bibl': (1, 2), 'biog': (1, 2, 3), 'Can': (1,), 'ca': (1,), 'cert': (2, 3, 4, 5),
    'cgs,c.g.s.,CGS': (1,), 'chm': (1,), 'cl': (1,), 'cm,cm.': (1,), 'compar': (1,), 'cos': (1,),
    'cps': (1,), 'cs': (1,), 'cw': (1,), 'D.C.,DC,d.c.,dc': (1,), 'DPhil': (1,), 'db,dB': (1, 2),
    'defs': (1,), 'dl': (1,), 'dpt': (1, 2), 'expwy': (1,), 'Flem,Flem.': (1,), 'Flor': (1,),
    'ff': (1,), 'fn': (1,), 'fpm': (1,), 'fps': (1,), 'ft-lb': (1,), 'Gmc,Gmc.': (1,), 'Gu': (1,),
    'Hb': (1,), 'hdbk': (1,), 'imper': (1,), 'in,in.': (25,), 'ips,i.p.s.': (1,), 'Jnr': (1,),
    'K.P.H.,KPH,k.p.h.,kph': (1,), 'Kl.,Kl': (1,), 'Kn': (1,), 'kc': (1,), 'kc/s': (1,),
    'kg.,kg': (1,), 'kw,KW': (1,), 'kwh,kwhr,KWh,K.W.H.': (1,), 'L,l': (6,), 'Lib': (1,),
    'lit': (2, 3, 4), 'M,m': (1, 2, 3), 'M.Sgt': (1,), 'MS,MS.,ms.,ms': (1, 2), 'MajGen': (1,),
    'Mod.E.,ModE': (1,), 'meteorol': (1, 2), 'mg': (1,), 'mus': (1, 2), 'Nfld,Nfd.': (1,),
    'natl': (1,), 'O,o': (6,), 'oz': (1,), 'P,p': (1,), 'ppm': (1,), 'R and R': (1,),
    'R.I,RI': (1,), 'Ry,Rwy': (1,), 'rct': (1, 2), "recd.,rec'd.": (1,), 'recip': (1, 2),
    'rh': (1,), 'riv': (1,), 'rom': (1,), 'rte': (1,), 'secy.,secy': (1,), 'ser': (1, 2, 3),
    'surg': (1, 2, 3), 'tkt': (1,), 'tsp': (1, 2), 'U/W,u/w': (1,), 'ult': (1, 2), 'vhf,VHF': (1,),
    'vl': (1,), 'vlf,VLF': (1,), 'W,w': (1, 2, 6, 7, 8), 'W.W.I': (1,), 'W.W.II': (1,), 'w/': (1,),
    'w/o': (1,), 'wpn': (1,), 'X,x': (1,),
}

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
    "(法律用語で)": "《法》", "(法律用語)": "《法》",
}

# 組み合わせのラベル: 登録されたタグ (使用域・地域) を 2 つ以上、「・」を挟んでまたは続けて書いたもの
LABEL = r"(?:米|英|俗|話|文|古|まれ)"
COMBINED = re.compile(rf"《({LABEL}(?:・?{LABEL})+)》")
COMBINED_KEEP = {"米・英話"}

FIXES_TAG = os.path.join(HERE, "fixes-tag.txt")
FIXES_TAG_HEADER = "# 品詞以外のタグの修正。tags_fix.py --write が書き出す。作者の承認の後に apply.py --fixes で当てる。形式は README.md を参照"
# 節の順 (規則の番号の順)
RULES = ("差別表現", "組み合わせのラベル", "略", "別の書き方", "法")

# 日本語の文字
JAPANESE = re.compile(r"[ぁ-んァ-ヴ一-龥]")


def is_abbr_word(word):
    return all(ABBR_WORD.match(w.strip()) for w in word.split(","))


def split_combined(m):
    if m[1] in COMBINED_KEEP:
        return m[0]
    return "".join(f"《{t}》" for t in re.findall(LABEL, m[1]))


def fix_sense(word, i, sense, stats):
    for old, new in VARIANTS.items():
        if old in sense:
            stats["法" if new == "《法》" else "別の書き方"] += sense.count(old)
            sense = sense.replace(old, new)
    if (word, i) in DISCRIM and "《差別表現》" not in sense:
        stats["差別表現"] += 1
        sense = "《差別表現》" + sense
    new = COMBINED.sub(split_combined, sense)
    if new != sense:
        stats["組み合わせのラベル"] += 1
        sense = new
    if ((is_abbr_word(word) or i in ABBR_EXTRA.get(word, ())) and not JAPANESE.search(sense) and not sense.lstrip().startswith("=")
            and "《略》" not in sense):
        stats["略"] += 1
        sense = "《略》" + sense.lstrip()
    return sense


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--write", action="store_true", help="fixes-tag.txt に書き出す (省略時は一覧と集計だけ)")
    args = parser.parse_args()

    stats = collections.Counter()
    seen = set()
    entries = collections.defaultdict(list)  # 節 → [(修正前, 修正後)]
    for letter in LETTERS:
        path = os.path.join(SRC, f"{letter}.txt")
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        for line in lines:
            if "\t" not in line:
                continue
            word, meaning = line.split("\t", 1)
            senses = split_senses(meaning)
            if SEP.join(senses) != meaning:
                sys.exit(f"区分に分けて戻すと元に戻らない: {word}")
            before = collections.Counter(stats)
            new = [fix_sense(word, i, s, stats) for i, s in enumerate(senses, 1)]
            for i in range(1, len(senses) + 1):
                if (word, i) in DISCRIM or i in ABBR_EXTRA.get(word, ()):
                    seen.add((word, i))
            if new != senses:
                after = f"{word}\t{SEP.join(new)}"
                rule = next(r for r in RULES if stats[r] > before[r])
                entries[rule].append((line, after))
                print(f"- {line}\n+ {after}\n")
    missing = (DISCRIM | {(w, i) for w, v in ABBR_EXTRA.items() for i in v}) - seen
    if missing:
        sys.exit(f"src/ にない区分: {sorted(missing)}")
    print("変わる区分:", dict(stats) or "なし")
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


if __name__ == "__main__":
    main()
