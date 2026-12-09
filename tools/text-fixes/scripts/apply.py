"""修正の記録 fixes.txt を src/ に適用する (標準ライブラリのみ)。

--tags のときは、修正の記録の代わりに品詞以外のタグを src/ に入れて整える (後述)。

fixes.txt の形式:
  「## <誤りの種類>」の行は種類の見出し。それ以外の「#」で始まる行は注記。
  1 つの修正は次の 2 行 (理由があれば 3 行) で、修正ごとに空行で区切る。
    [<理由>]
    - <修正前の行>
    + <修正後の行>
  行は src/ と同じ「見出し語<TAB>訳語」。1 つの見出し語は 1 回だけ現れる。
「+」の行が src/ にすでにあるものは適用済みとして扱う (再実行しても失敗にしない)。
「-」の行とも「+」の行とも一致しないものは適用せずに報告する。
適用した後、各行を見出し語の頭文字のファイルに置き、ファイルの中を見出し語の UTF-8 のバイト順に並べる
(tools/check_quality.py の検査に合わせる。見出し語の綴りを直した行の位置が変わる)。
fixes.txt は check.py decide が書き出す (このファイルの write_fixes を使う)。

使い方 (リポジトリの最上位で):
  python3 tools/text-fixes/scripts/apply.py           # 適用できるかの確認だけ
  python3 tools/text-fixes/scripts/apply.py --write   # src/ を書き換える
  python3 tools/text-fixes/scripts/apply.py --fixes tools/text-fixes/fixes-pos.txt --write
  python3 tools/text-fixes/scripts/apply.py --tags           # 変わる行の一覧と規則ごとの集計
  python3 tools/text-fixes/scripts/apply.py --tags --write   # src/ を書き換える (作者の承認の後)

品詞以外のタグ (--tags):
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
     先頭に移す。区分全体に付くとみなせないもの (common.trailing_tags の条件) と、《U》《C》が名詞でない
     区分に付いているもの (タグの誤り) は扱わない
  5. 略: 見出し語が略語らしく (ABBR_WORD: 末尾がピリオド、または大文字 2 字以上だけ)、訳語が英語の展開だけ
     (日本語を含まず、「=」で始まらない) の区分の先頭に《略》を入れる。略語らしくない見出し語 (arith・cert
     など) の区分は tag.tsv に載せる
  6. tag.tsv: 載っているタグのうち、区分の先頭にないものを先頭に入れる
"""

import argparse
import collections
import os
import re
import sys

from common import (ABBR_WORD, COUNT_TAGS, HERE, LABEL_TAGS, LETTERS, POS_PATH, SEP, SRC, lead_tags,
                    read_pos, split_senses, trailing_tags)

FIXES = os.path.join(HERE, "fixes.txt")
TAG_PATH = os.path.join(HERE, "tag.tsv")
COMBINED_PATH = os.path.join(HERE, "tag-combined.tsv")

FIXES_HEADER = "# 本文の誤り。check.py decide が書き出し、人が確認して直す。形式は README.md を参照"
# fixes.txt の節の順。関係する種類を並べる (どの節に入れるかは check.KINDS の順で決める)
SECTIONS = ("区切りの不足", "区切りの過剰", "括弧の巻き込み", "括弧", "重複",
            "訳語と見出し語の不一致", "取り違え", "欠落", "注釈の混入",
            "誤字", "文法", "書式", "見出し語の綴りの誤り")


class FormatError(Exception):
    pass


def parse_fixes(path=FIXES):
    """修正の記録を読み、[{"kind": 種類, "reason": 理由 (なければ ""), "before": 修正前の行,
    "after": 修正後の行}] を返す。ファイルがなければ空。形式が崩れていれば FormatError。"""
    if not os.path.exists(path):
        return []
    entries, seen = [], set()
    kind, rec = None, []
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    for n, line in enumerate(lines + [""], 1):
        where = f"{os.path.basename(path)}:{n}"
        if line and not line.startswith("#"):
            rec.append((where, line))
            continue
        if rec:
            if len(rec) not in (2, 3):
                raise FormatError(f"{rec[0][0]}: 修正が「[理由]」「- 修正前」「+ 修正後」の行でない")
            reason = rec.pop(0)[1] if len(rec) == 3 else ""
            if reason.startswith(("- ", "+ ")):
                raise FormatError(f"{rec[0][0]}: 「-」「+」の行が多い")
            (w1, before), (w2, after) = rec
            for w, text, mark in ((w1, before, "- "), (w2, after, "+ ")):
                if not text.startswith(mark) or "\t" not in text:
                    raise FormatError(f"{w}: 「{mark.strip()} 見出し語<TAB>訳語」の行でない")
            if kind is None:
                raise FormatError(f"{w1}: 種類の見出しの前に修正がある")
            word = before[2:].split("\t", 1)[0]
            if word in seen:
                raise FormatError(f"{w1}: {word} が重複している")
            seen.add(word)
            entries.append({"kind": kind, "reason": reason, "before": before[2:], "after": after[2:]})
            rec = []
        if line.startswith("## "):
            kind = line[3:]
    return entries


def head(line):
    return line.split("\t", 1)[0]


def src_order(src=SRC):
    """src/ の見出し語の順 {見出し語: 番号}。"""
    words = []
    for name in sorted(n for n in os.listdir(src) if re.fullmatch(r"[a-z]\.txt", n)):
        with open(os.path.join(src, name), encoding="utf-8") as f:
            words += [head(line) for line in f.read().split("\n") if line]
    return {word: i for i, word in enumerate(words)}


def write_fixes(entries, path=FIXES):
    order = src_order()
    # すべての修正に理由がある節を先に置き、節の中は理由のある修正を先に置く
    all_reasoned = {k for k in SECTIONS if all(e["reason"] for e in entries if e["kind"] == k)}
    entries = sorted(entries, key=lambda e: (e["kind"] not in all_reasoned, SECTIONS.index(e["kind"]),
                                             not e["reason"], order.get(head(e["before"]), len(order))))
    out = [FIXES_HEADER]
    kind = None
    for e in entries:
        if e["kind"] != kind:
            kind = e["kind"]
            out += ["", f"## {kind}"]
        out += [""] + ([e["reason"]] if e["reason"] else []) + ["- " + e["before"], "+ " + e["after"]]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def src_file(word):
    """見出し語を入れる src/ のファイル名。tools/split-text.php と同じく、英字で始まらなければ a.txt。"""
    ch = word[:1].lower()
    return f"{ch}.txt" if re.fullmatch(r"[a-z]", ch) else "a.txt"


def sort_key(line):
    """tools/check_quality.py と同じく、見出し語の UTF-8 のバイト順。"""
    return head(line).encode("utf-8")


def apply(args):
    try:
        todo = {head(e["before"]): e for e in parse_fixes(args.fixes)}
    except FormatError as e:
        sys.exit(f"形式の誤り: {e}")
    names = sorted(n for n in os.listdir(args.src) if re.fullmatch(r"[a-z]\.txt", n))
    old = {}
    for name in names:
        with open(os.path.join(args.src, name), encoding="utf-8") as f:
            old[name] = [line for line in f.read().split("\n") if line]
    # 適用し、見出し語の頭文字のファイルに振り分ける
    new = {name: [] for name in names}
    # 適用済みの判定用 (修正後の行 -> todo のキー。見出し語の綴りを直した行も引けるように行全体で引く)
    done = {e["after"]: word for word, e in todo.items()}
    applied = already = 0
    for name in names:
        for line in old[name]:
            e = todo.get(head(line))
            if e is not None and line == e["before"]:
                del todo[head(line)]
                line = e["after"]
                applied += 1
            elif line in done and done[line] in todo:
                del todo[done[line]]
                already += 1
            new.setdefault(src_file(head(line)), []).append(line)
    # 並べ替える (同じ見出し語の順は変えない)
    resorted = []
    for name, lines in new.items():
        before = list(lines)
        lines.sort(key=sort_key)
        if lines != before:
            resorted.append(name)
    files = [name for name in new if new[name] != old.get(name)]
    if args.write:
        for name in files:
            with open(os.path.join(args.src, name), "w", encoding="utf-8") as f:
                f.write("".join(line + "\n" for line in new[name]))
    print(f"{'適用' if args.write else '適用できる'} {applied} 行、適用済み {already} 行"
          f" ({'書き換えた' if args.write else '書き換える'}ファイル {len(files)}、うち並べ替え {', '.join(resorted) or 'なし'})",
          file=sys.stderr)
    for word in todo:
        print(f"  適用できない (src/ の行が修正前とも修正後とも違う、または見出し語がない): {word}", file=sys.stderr)
    sys.exit(0 if not todo else 1)


# --tags: 品詞以外のタグ
TAG_RULES = ("組み合わせのラベル", "別の書き方", "法", "後ろのタグ", "略", "tag.tsv")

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
# 名詞の区分の値 (末尾の《U》《C》を移してよい区分。固 は scan.py uc の固有名詞)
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


def apply_tags(args):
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
                lines_by_rule[next(r for r in TAG_RULES if line_stats[r])] += 1
    if tag:
        sys.exit(f"src/ にない見出し (tag.tsv): {', '.join(list(tag)[:10])}")
    print("変わる区分 (規則ごと):", {r: stats[r] for r in TAG_RULES if stats[r]} or "なし")
    print("変わる行 (最初の規則ごと):", {r: lines_by_rule[r] for r in TAG_RULES if lines_by_rule[r]} or "なし")
    if args.write:
        for path, lines in changed.items():
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        print(f"src/ を書き換えた ({len(changed)} ファイル)")



def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixes", default=FIXES, help="修正の記録 (既定: tools/text-fixes/fixes.txt)")
    ap.add_argument("--src", default=SRC, help="適用先の src/ (既定: リポジトリの src/)")
    ap.add_argument("--tags", action="store_true",
                    help="修正の記録の代わりに、品詞以外のタグを入れて整える (tag.tsv・tag-combined.tsv)")
    ap.add_argument("--write", action="store_true", help="src/ を書き換える (指定しなければ確認だけ)")
    args = ap.parse_args()
    apply_tags(args) if args.tags else apply(args)


if __name__ == "__main__":
    main()
