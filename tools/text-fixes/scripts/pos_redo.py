"""pos.tsv の一部の区分の品詞を LLM で付け直す (標準ライブラリのみ)。

pos_tags.py の規則で決まらなかった区分のうち、次のものが対象 (人の方針):
  - 値が 略 の区分 (略語は、意味を示す区分には品詞を付ける。元の語を参照させるだけの区分には付けない)
  - 値が `-` で、訳語が《…》の注記だけの区分 (用法の小見出し。the の注記を 冠 にしたのと同じく、
    その用法での品詞を付ける)
  - 値が `-` で、《複合語を作って》などの語の要素の区分 (意味の品詞を付ける)
  - 値が `-` で、上のどれでもないが意味を示している区分 (EXTRA)

サブコマンド (リポジトリの最上位で python3 tools/text-fixes/scripts/pos_redo.py <サブコマンド> ...):
  list     対象の区分を表示する
  tag      ローカル LLM に対象の区分の品詞を付けさせ、work/redo/<モデル>.jsonl に足す。
           見出しの訳語をすべて番号付きで示し、対象の区分の番号だけを答えさせる。
           採否の記録のある区分は除く (再試行は、記録より後の答えがなければ出させ直す)
  compare  2 つのモデルの答えを突き合わせ、work/redo/compare.tsv に書き出す
           (見出し語, 区分番号, 一致, A の記号, B の記号, 区分の訳語)。採否の記録のある区分は除く
  decide   採否を work/redo/decisions.tsv に記録する。標準入力 (または --file) から
           「見出し語<TAB>区分番号<TAB>採用<TAB>理由」を読む。採用は次のどれか:
             モデルの名前  その答えを採る (一致したものも、どちらかの名前で採る)
             再試行        どちらも採らない。理由を添えて、次の tag で出させ直す
             保留          決めずに残す
             人:値         人が決めた値
           Claude はモデルの答えから選ぶだけで、値を書かない
  apply    採否の記録の値を pos.tsv に当てる (--write のとき。省略時は表示だけ)

区分は訳語で照合するので、src/ の訳語が変わった区分には当たらない。同じ区分は後の記録が優先。
LLM のプロンプトは PROMPT.md の「## redo」の節。
"""

import argparse
import collections
import datetime
import json
import os
import re
import sys

from common import (DEFAULT_NAMES, HERE, LETTERS, WORK, CallError, load_prompt, read_src, read_words,
                    split_senses)
from llm import PROVIDERS, chat, content_of

POS_PATH = os.path.join(HERE, "pos.tsv")
REDO = os.path.join(WORK, "redo")
DECISIONS = os.path.join(REDO, "decisions.tsv")

# 答えに使える記号 (順は兼ねる記号を並べる順)
SYMBOLS = ["名", "代", "形", "副", "他", "自", "前", "接", "間", "冠", "助", "縮"]

NOTE_ONLY = re.compile(r"(\s*《[^《》]*》)+\s*")
COMPOUND = re.compile(r"複合語|の意(味)?を表す")

# 値が `-` で、意味を示している区分 (2026-12-07 の洗い出しの「その他」)。見出し語と区分番号 (1 から)
EXTRA = {
    ("'s", 1), ("demand", 5), ("dotted", 2), ("heck", 2), ("let", 3), ("loop", 2), ("more", 8),
    ("no", 9), ("not", 3), ("not", 4), ("parcel post", 2), ("qui vive", 2),
    ("South-West Africa", 2), ("scull", 2), ("squaw", 1), ("wilco", 2),
}

BATCH_WORDS = 10
MAX_TOKENS_BASE = 300
MAX_TOKENS_PER_TARGET = 40


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def read_pos(path=POS_PATH):
    with open(path, encoding="utf-8") as f:
        return [(fields[0], fields[1:]) for fields in (line.rstrip("\n").split("\t") for line in f)]


def is_target(word, i, sense, value):
    if value == "略":
        return True
    if value != "-":
        return False
    return bool(NOTE_ONLY.fullmatch(sense) or COMPOUND.search(sense) or (word, i + 1) in EXTRA)


def load_items():
    """[(見出し語, 訳語, 区分のリスト, 値のリスト, 対象の番号のリスト)] を src/ の順に返す。"""
    pos = dict(read_pos())
    items = []
    for letter in LETTERS:
        for _, word, meaning in read_src(letter):
            senses, values = split_senses(meaning), pos[word]
            if len(senses) != len(values):
                sys.exit(f"区分の数が合わない: {word} (pos_tags.py を先に当てる)")
            targets = [i for i, (s, v) in enumerate(zip(senses, values)) if is_target(word, i, s, v)]
            if targets:
                items.append((word, meaning, senses, values, targets))
    return items


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def model_path(name):
    return os.path.join(REDO, f"{name}.jsonl")


def load_answers(name):
    """{(見出し語, 区分の訳語): (記号, 時刻)}。後の記録が優先。"""
    answers = {}
    for rec in read_jsonl(model_path(name)):
        senses = split_senses(rec["meaning"])
        for key, sym in rec["pos"].items():
            answers[(rec["word"], senses[int(key) - 1])] = (sym, rec["time"])
    return answers


def load_decisions():
    """{(見出し語, 区分の訳語): {採用, 値, 理由, 時刻}}。後の行が優先。"""
    result = {}
    if not os.path.exists(DECISIONS):
        return result
    with open(DECISIONS, encoding="utf-8") as f:
        next(f, None)
        for line in f:
            word, sense, choice, value, reason, time = line.rstrip("\n").split("\t")
            result[(word, sense)] = {"choice": choice, "value": value, "reason": reason, "time": time}
    return result


def is_open(decision, answer_time=None):
    """採否が決まっていない (記録がない、保留、まだ出させ直していない再試行) なら True。"""
    if decision is None or decision["choice"] == "保留":
        return True
    if decision["choice"] == "再試行":
        return answer_time is None or answer_time <= decision["time"]
    return False


def normalize_symbol(sym):
    sym = sym.strip()
    if sym in ("-", "?") or sym in SYMBOLS:
        return sym
    parts = [p.strip() for p in sym.split(",")]
    if len(parts) == 2 and parts[0] != parts[1] and all(p in SYMBOLS for p in parts):
        return ",".join(sorted(parts, key=SYMBOLS.index))
    return None


def make_body(batch, retries):
    lines = ["以下が入力です。"]
    for word, meaning, senses, values, targets in batch:
        lines += ["", f"## {word}"]
        for i, s in enumerate(senses):
            mark = "[対象] " if i in targets else ""
            lines.append(f"{i + 1}. {mark}{s}")
        notes = retries.get(word) or []
        if notes:
            lines.append("前回の答え (採用されなかった):")
            for i, prev, reason in notes:
                lines.append(f"- 区分 {i + 1}: {prev} (採用されなかった理由: {reason})")
    return "\n".join(lines) + "\n"


def parse_response(text):
    """返答を {見出し語: {番号: 記号の文字列}} にする (同じ見出し語は最初のもの)。"""
    result, current = {}, None
    for line in text.splitlines():
        line = line.rstrip("\r")
        if line.startswith("```"):
            continue
        if line.startswith("## "):
            word = line[3:].strip()
            current = None if word in result else result.setdefault(word, {})
        elif line.strip() and current is not None:
            cols = [c.strip() for c in line.split("\t")]
            if len(cols) >= 2:
                current.setdefault(cols[0].rstrip("."), cols[1])
    return result


def validate(targets, answer):
    """{番号の文字列: 記号} か、エラー文字列を返す。"""
    if answer is None:
        return "返答に見出しがない"
    expected = {str(i + 1) for i in targets}
    if set(answer) != expected:
        return f"番号が違う ({sorted(answer)} / {sorted(expected)})"
    result = {}
    for key, sym in answer.items():
        norm = normalize_symbol(sym)
        if norm is None:
            return f"記号が不正: {key} {sym}"
        result[key] = norm
    return result


def tag_main(args):
    name = args.name or DEFAULT_NAMES[args.provider]
    prompt = load_prompt("redo")
    decisions = load_decisions()
    answers = load_answers(name)
    words = read_words(args.words)
    todo, retries = [], {}
    for word, meaning, senses, values, targets in load_items():
        if words and word not in words:
            continue
        open_targets = []
        for i in targets:
            d = decisions.get((word, senses[i]))
            ans = answers.get((word, senses[i]))
            if d is None:
                if ans and not args.redo:
                    continue  # 答え済み
            elif d["choice"] == "再試行" and is_open(d, ans[1] if ans else None):
                retries.setdefault(word, []).append((i, d["value"] or "-", d["reason"]))
            else:
                continue  # 決まった区分と保留
            open_targets.append(i)
        if open_targets:
            todo.append((word, meaning, senses, values, open_targets))
    print(f"{name}: {len(todo)} 見出し、{sum(len(t[4]) for t in todo)} 区分", file=sys.stderr)
    os.makedirs(REDO, exist_ok=True)
    path = model_path(name)
    queue = [todo[k:k + BATCH_WORDS] for k in range(0, len(todo), BATCH_WORDS)]
    while queue:
        batch = queue.pop(0)
        n_targets = sum(len(t[4]) for t in batch)
        max_tokens = MAX_TOKENS_BASE + MAX_TOKENS_PER_TARGET * n_targets
        try:
            # temperature は指定しない (サーバーの既定値)。0 にすると繰り返しに入りやすい
            res = chat([{"role": "user", "content": prompt + make_body(batch, retries)}],
                       provider=args.provider, model=args.model, host=args.host,
                       timeout=args.timeout, max_tokens=max_tokens)
        except Exception as e:
            raise CallError(e) from e
        truncated = res["choices"][0].get("finish_reason") == "length"
        parsed = {} if truncated else parse_response(content_of(res))
        failed = []
        with open(path, "a", encoding="utf-8") as f:
            for item in batch:
                word, meaning, _, _, targets = item
                result = "出力が上限で打ち切られた" if truncated else validate(targets, parsed.get(word))
                if isinstance(result, str):
                    print(f"  {word}: {result}", file=sys.stderr)
                    failed.append(item)
                    continue
                rec = {"word": word, "meaning": meaning, "pos": result, "time": now()}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if failed and len(batch) > 1:
            queue = [[item] for item in failed] + queue  # 1 見出しずつ送り直す
        elif failed:
            print(f"  {failed[0][0]}: 失敗 (次の tag で再び送る)", file=sys.stderr)
        print(f"  残り {len(queue)} 組", file=sys.stderr)


def compare_main(args):
    a, b = args.names
    ans_a, ans_b = load_answers(a), load_answers(b)
    decisions = load_decisions()
    rows, stats = [], collections.Counter()
    for word, _, senses, _, targets in load_items():
        for i in targets:
            key = (word, senses[i])
            ra, rb = ans_a.get(key), ans_b.get(key)
            if ra is None or rb is None:
                stats["答えが揃わない"] += 1
                continue
            d = decisions.get(key)
            if d and d["choice"] == "再試行" and is_open(d, min(ra[1], rb[1])):
                stats["再試行の答え待ち"] += 1
                continue
            if not is_open(d, max(ra[1], rb[1])) or (d and d["choice"] == "保留"):
                stats["採否の記録あり"] += 1
                continue
            same = "同" if ra[0] == rb[0] else "違"
            stats[same] += 1
            rows.append([word, str(i + 1), same, ra[0], rb[0], senses[i]])
    path = os.path.join(REDO, "compare.tsv")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\t".join(["見出し語", "区分", "一致", a, b, "区分の訳語"]) + "\n")
        for row in rows:
            f.write("\t".join(row) + "\n")
    print(f"{path}: {dict(stats)}")


def decide_main(args):
    names = args.names
    answers = {n: load_answers(n) for n in names}
    items = {word: senses for word, _, senses, _, _ in load_items()}
    text = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t")
        if len(cols) != 4:
            sys.exit(f"列の数が 4 でない: {line}")
        word, num, choice, reason = cols
        senses = items.get(word)
        if senses is None or not num.isdigit() or not 1 <= int(num) <= len(senses):
            sys.exit(f"対象にない区分: {word} {num}")
        sense = senses[int(num) - 1]
        if choice in names:
            ans = answers[choice].get((word, sense))
            if ans is None:
                sys.exit(f"{choice} の答えがない: {word} {num}")
            value = ans[0]
        elif choice == "再試行":
            prev = [f"{n} {answers[n][(word, sense)][0]}" for n in names if (word, sense) in answers[n]]
            value = "、".join(prev)
        elif choice == "保留":
            value = ""
        elif choice.startswith("人:"):
            value = normalize_symbol(choice[2:])
            if value is None:
                sys.exit(f"記号が不正: {line}")
            choice = "人"
        else:
            sys.exit(f"採用が不正: {line}")
        out.append([word, sense, choice, value, reason, now()])
    os.makedirs(REDO, exist_ok=True)
    new = not os.path.exists(DECISIONS)
    with open(DECISIONS, "a", encoding="utf-8") as f:
        if new:
            f.write("\t".join(["見出し語", "区分の訳語", "採用", "値", "理由", "時刻"]) + "\n")
        for row in out:
            f.write("\t".join(row) + "\n")
    print(f"記録した: {len(out)} 件 ({DECISIONS})")


def apply_main(args):
    decisions = load_decisions()
    targets = {}
    for word, _, senses, _, idx in load_items():
        for i in idx:
            targets[(word, senses[i])] = i
    rows = read_pos()
    stats, out = collections.Counter(), []
    src = {word: split_senses(meaning) for letter in LETTERS for _, word, meaning in read_src(letter)}
    for word, values in rows:
        values = list(values)
        for i, sense in enumerate(src[word]):
            d = decisions.get((word, sense))
            if d is None or d["choice"] in ("再試行", "保留") or (word, sense) not in targets:
                continue
            stats[(values[i], d["value"])] += 1
            values[i] = d["value"]
        out.append("\t".join([word] + values))
    for (old, new), n in sorted(stats.items(), key=lambda kv: -kv[1]):
        print(f"  {old} → {new}\t{n}")
    if args.write:
        with open(POS_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        print(f"書き出した: {POS_PATH}")


def list_main(args):
    stats = collections.Counter()
    for word, _, senses, values, targets in load_items():
        for i in targets:
            stats[values[i]] += 1
            print(f"{word}\t{i + 1}\t{values[i]}\t{senses[i]}")
    print(f"{sum(stats.values())} 区分 {dict(stats)}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="対象の区分を表示する")
    p = sub.add_parser("tag", help="LLM に対象の区分の品詞を付けさせる")
    p.add_argument("--provider", choices=PROVIDERS, default="strata")
    p.add_argument("--model")
    p.add_argument("--host")
    p.add_argument("--name", help="記録の名前 (既定: qwen / gemma)")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--words", help="対象を絞る見出し語のファイル (1 行 1 語)")
    p.add_argument("--redo", action="store_true", help="答え済みの区分も出させ直す")
    p = sub.add_parser("compare", help="2 つのモデルの答えを突き合わせる")
    p.add_argument("--names", nargs=2, default=["qwen", "gemma"])
    p = sub.add_parser("decide", help="採否を記録する")
    p.add_argument("--names", nargs=2, default=["qwen", "gemma"])
    p.add_argument("--file")
    p = sub.add_parser("apply", help="採否の記録の値を pos.tsv に当てる")
    p.add_argument("--write", action="store_true")
    args = parser.parse_args()
    {"list": list_main, "tag": tag_main, "compare": compare_main, "decide": decide_main,
     "apply": apply_main}[args.cmd](args)


if __name__ == "__main__":
    main()
