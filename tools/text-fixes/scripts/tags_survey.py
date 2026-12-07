"""tags.tsv の品詞以外のタグが src/ にどう付いているかを数える (標準ライブラリのみ)。

機械的に数えられることだけを集計する。値は変えない。

  1. 登録されたタグ: 品詞以外のタグごとに、使われた数と位置 (区分の先頭のタグの並びか、区分の途中か)。
     途中のものは、後に英語が続く (対応語・略形の表示: 「(《英》aeroplane)」)、「;」などの後で訳語に付く、
     そのほか、に分ける
  2. 旧表記の残り: tags.tsv の old 列の表記が残っている数。「頭韻[法]」のように語に続く括弧は
     省略できる部分の括弧なので数えない (直前が漢字・かな・カナでないものだけ数える)
  3. 登録されていないラベル: 文法の注記 (《+…》《the~》など) を除いた短い《…》。そのうち、登録された
     タグの組み合わせ (《米話》《古・文》) と、それに「おもに」などを付けたもの (《おもに英》) を分けて数える
  4. 括弧の分野ラベル: 区分の先頭の【…】と、[…] のうち漢字 1〜3 字のもの (途中の [] は省略できる部分)
  5. 《略》: 書き方 (区分の先頭か、「《略》Ala.」のように後に略形を示す表示か) と、略語らしい見出し語の
     うち《略》のないもの
  6. 《U》《C》: pos.tsv で名詞の区分 (名・U・C) のうち《U》《C》のないもの、区分の途中にだけあるもの、
     区分の先頭のタグの並びでの順 (《米》《C》か《C》《米》か)
  7. 《差別表現》: タグの数と、差別的な表現であることを訳語の文で示すがタグのない区分 (DISCRIM)

リポジトリの最上位で実行する:
  python3 tools/text-fixes/scripts/tags_survey.py              # 集計
  python3 tools/text-fixes/scripts/tags_survey.py -o 出力先     # 集計と、項目ごとの一覧 (TSV)
"""

import argparse
import collections
import csv
import os
import re

from common import HERE, LETTERS, ROOT, read_src, split_senses
from pos_tags import POS_PATH, lead_tags, read_pos

TAGS_PATH = os.path.join(ROOT, "tags.tsv")

TAG = re.compile(r"《([^《》]*)》")
LEADS = re.compile(r"(\s*《[^《》]*》)*")

# 文法の注記 (タグではない): 《+…》、《the~》《a ~》、『』や〈〉を含むもの
GRAMMAR = re.compile(r"^\+|^(the|a|an)\s*~|[『』〈〉~…]")

# 登録されたタグの組み合わせ (「おもに」などの前置きを含む)
COMBINED = re.compile(r"(おもに|主に|時に|しばしば|通例|まれに)?"
                      r"(米|英|俗|話|文|古|まれ|略|法)([・,、]?(米|英|俗|話|文|古|まれ|略|法))*")

# 括弧の分野ラベルらしいもの (区分の先頭)
DOMAIN_BRACKETS = re.compile(r"\s*(【[^【】]{1,6}】|\[[一-龥]{1,3}\])")

# 旧表記の直前にあれば、省略できる部分の括弧とみなす文字
WORD_CHAR = re.compile(r"[一-龥ぁ-んァ-ヴー々]")

# 《略》の後に略形 (英字) が続く表示
ABBR_FORM = re.compile(r"《略》\s*『?[A-Za-z]")

# 途中のタグの分け方
MID_KINDS = ("後に英語", "; の後", "そのほか")


def mid_kind(sense, start, end):
    if re.match(r"\s*『?[A-Za-z.\\￠￡$0-9=]", sense[end:end + 3]):
        return "後に英語"
    if start and sense[start - 1] in ";；,、":
        return "; の後"
    return "そのほか"


# 差別的な表現であることを示す文
DISCRIM = re.compile(r"差別的表現|差別的で|差別的・|侮蔑|使用を避け|使用は避け|推奨されない")

# 略語らしい見出し語: 末尾がピリオド、または大文字 2 字以上だけ (区切りの「,」を除く)
ABBR_WORD = re.compile(r"^[A-Za-z.&/]*\.$|^[A-Z][A-Z&/]+$")


def read_tags():
    with open(TAGS_PATH, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    tags = {r["tag"][1:-1]: r for r in rows}
    other = {t: r for t, r in tags.items() if r["category"] != "品詞"}
    old = {}
    for t, r in other.items():
        for o in r["old"].split():
            old[o] = t
    return tags, other, old


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-o", "--output", help="項目ごとの一覧を書き出すディレクトリ")
    args = parser.parse_args()

    tags, other, old = read_tags()
    pos = dict(read_pos(POS_PATH))
    keys = list(other)
    lists = collections.defaultdict(list)
    use = collections.Counter()        # (タグ, 位置) の数
    old_count = collections.Counter()
    unreg = collections.Counter()
    unreg_ex = {}
    domain = collections.Counter()
    domain_ex = {}
    order = collections.Counter()
    abbr = collections.Counter()
    noun = collections.Counter()
    sabetsu = collections.Counter()

    for letter in LETTERS:
        for _, word, meaning in read_src(letter):
            senses = split_senses(meaning)
            values = pos[word]
            word_has_abbr = False
            for i, (sense, value) in enumerate(zip(senses, values), 1):
                lead = lead_tags(sense)
                found = TAG.findall(sense)
                # 1. 登録されたタグの位置
                rest = list(found)
                for t in lead:
                    rest.remove(t)
                for t in lead:
                    if t in other:
                        use[(t, "先頭の並び")] += 1
                for m in TAG.finditer(sense, LEADS.match(sense).end()):
                    t = m[1]
                    if t in other:
                        kind = mid_kind(sense, m.start(), m.end())
                        use[(t, kind)] += 1
                        lists["途中のタグ"].append((word, i, f"{t}\t{kind}", sense))
                # 2. 旧表記
                for o, t in old.items():
                    k = sense.find(o)
                    while k >= 0:
                        if not (k and WORD_CHAR.match(sense[k - 1])):
                            old_count[o] += 1
                            lists["旧表記"].append((word, i, o, sense))
                        k = sense.find(o, k + 1)
                # 3. 登録されていないラベル
                for t in found:
                    if t in tags or GRAMMAR.search(t) or len(t) > 10:
                        continue
                    unreg[t] += 1
                    unreg_ex.setdefault(t, (word, i, sense))
                # 4. 括弧の分野ラベル
                if (m := DOMAIN_BRACKETS.match(sense)):
                    label = m[1]
                    domain[label] += 1
                    domain_ex.setdefault(label, (word, i, sense))
                # 5. 《略》
                if "略" in found:
                    if "略" in lead:
                        abbr["区分の先頭の並び"] += 1
                        word_has_abbr = True
                    elif ABBR_FORM.search(sense):
                        abbr["途中で後に略形を示す (《略》Ala. など)"] += 1
                    else:
                        abbr["そのほかの途中"] += 1
                        lists["略_途中"].append((word, i, "略", sense))
                # 6. 《U》《C》
                if value in ("名", "U", "C", "U,C", "C,U"):
                    has_lead = any(t in ("U", "C") for t in lead)
                    has_mid = any(t in ("U", "C") for t in rest)
                    if has_lead:
                        noun["先頭の並びにある"] += 1
                    elif has_mid:
                        noun["途中にだけある"] += 1
                        lists["UC_途中だけ"].append((word, i, value, sense))
                    else:
                        noun["ない"] += 1
                labels = [t for t in lead if t in other]
                if len(labels) >= 2 and any(t in ("U", "C") for t in labels):
                    first_uc = min(k for k, t in enumerate(labels) if t in ("U", "C"))
                    kind = "《U》《C》が先" if first_uc == 0 else "ほかのタグが先"
                    order[kind] += 1
                    if first_uc:
                        lists["UC_の前にタグ"].append((word, i, "".join(f"《{t}》" for t in labels), sense))
                # 7. 《差別表現》
                if "差別表現" in found:
                    sabetsu["タグあり"] += 1
                elif DISCRIM.search(sense):
                    sabetsu["文で示しタグなし"] += 1
                    lists["差別_タグなし"].append((word, i, "", sense))
            # 5. 略語らしい見出し語
            if all(ABBR_WORD.match(w.strip()) for w in word.split(",")):
                key = "《略》あり" if word_has_abbr else "《略》なし"
                abbr[f"略語らしい見出し語: {key}"] += 1
                if not word_has_abbr:
                    lists["略_見出し語"].append((word, 0, "", meaning))

    print("1. 登録されたタグ (先頭の並び / 途中: " + "・".join(MID_KINDS) + ")")
    for t in keys:
        mid = "\t".join(str(use[(t, k)]) for k in MID_KINDS)
        print(f"  《{t}》\t{other[t]['category']}\t{use[(t, '先頭の並び')]}\t{mid}")
    print("2. 旧表記の残り")
    for o, n in old_count.most_common():
        print(f"  {o}\t→ 《{old[o]}》\t{n}")
    combined = {t: n for t, n in unreg.items() if COMBINED.fullmatch(t)}
    print(f"3. 登録されていないラベル ({len(unreg)} 種類、{sum(unreg.values())} 個)")
    print(f"  登録されたタグの組み合わせ ({len(combined)} 種類、{sum(combined.values())} 個)")
    for t, n in sorted(combined.items(), key=lambda kv: -kv[1]):
        print(f"    《{t}》\t{n}\t{unreg_ex[t][0]}")
    print("  そのほか (上位)")
    for t, n in [(t, n) for t, n in unreg.most_common() if t not in combined][:60]:
        print(f"    《{t}》\t{n}\t{unreg_ex[t][0]}")
    print(f"4. 括弧の分野ラベル ({len(domain)} 種類、上位)")
    for t, n in domain.most_common(30):
        print(f"  {t}\t{n}\t{domain_ex[t][0]}")
    print("5. 《略》")
    for k, n in abbr.items():
        print(f"  {k}\t{n}")
    print("6. 名詞の区分 (pos.tsv の名・U・C) の《U》《C》")
    for k, n in noun.items():
        print(f"  {k}\t{n}")
    for k, n in order.items():
        print(f"  先頭の並びの順: {k}\t{n}")
    print("7. 《差別表現》")
    for k, n in sabetsu.items():
        print(f"  {k}\t{n}")

    if args.output:
        os.makedirs(args.output, exist_ok=True)
        for name, rows in lists.items():
            with open(os.path.join(args.output, f"{name}.tsv"), "w", encoding="utf-8") as f:
                for word, i, tag, sense in rows:
                    f.write(f"{word}\t{i}\t{tag}\t{sense}\n")
        with open(os.path.join(args.output, "未登録ラベル.tsv"), "w", encoding="utf-8") as f:
            for t, n in unreg.most_common():
                word, i, sense = unreg_ex[t]
                f.write(f"《{t}》\t{n}\t{word}\t{i}\t{sense}\n")
        with open(os.path.join(args.output, "分野ラベル.tsv"), "w", encoding="utf-8") as f:
            for t, n in domain.most_common():
                word, i, sense = domain_ex[t]
                f.write(f"{t}\t{n}\t{word}\t{i}\t{sense}\n")
        print(f"書き出した: {args.output}")


if __name__ == "__main__":
    main()
