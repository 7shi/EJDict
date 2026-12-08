"""名詞の区分の《U》《C》を、ローカル LLM で調べる (標準ライブラリのみ)。

pos.tsv の値が 名 の区分 (《U》《C》の付いていない名詞の区分) について、不可算 (U)・可算 (C)・両方
(U,C・C,U)・固有名詞 (固。新設する《固》の候補)・どれでもない (-) のどれかを答えさせる。2 つのモデルの答えを突き合わせ、候補を作る。
候補から何を採るかは人が決め、decide で記録して apply で pos.tsv に当てる。

サブコマンド (リポジトリの最上位で python3 tools/text-fixes/scripts/uc_scan.py <サブコマンド> ...):
  tag      見出しを対象の区分の数でまとめて送り、答えを work/ucscan/<モデル>.jsonl に足す。
           答えの記録がある見出し (訳語と対象の区分が同じもの) は送らない
  compare  2 つのモデルの答えを突き合わせ、work/ucscan/compare.tsv に書き出す
           (見出し語, 区分番号, A の答え, B の答え, 一致, 区分の訳語)
  decide   採否を work/ucscan/decisions.tsv に記録する。標準入力 (または --file) から
           「見出し語<TAB>区分番号<TAB>採用<TAB>理由」を読む。採用は次のどれか:
             モデルの名前  その答えを採る (一致したものも、どちらかの名前で採る)
             保留          決めずに残す (pos.tsv は 名 のまま)
             人:値         人が決めた値 (VALUES のどれか)
           Claude はモデルの答えから選ぶだけで、値を書かない
  apply    採否の記録の値を pos.tsv に当てる (--write のとき。省略時は表示だけ)。
           pos.tsv の値が 名 の区分だけを書き換えるので、何度当てても結果は変わらない。
           pos_tags.py と pos_redo.py apply の後に当てる。値が - の記録は当てない

区分は訳語で照合するので、src/ の訳語が変わった区分には当たらない。同じ区分は後の記録が優先。

LLM のプロンプトは PROMPT.md の「## ucscan」の節。
"""

import argparse
import collections
import json
import os
import sys

from common import (DEFAULT_NAMES, LETTERS, WORK, CallError, load_prompt, parse_letters, read_src,
                    read_words, split_senses)
from llm import PROVIDERS, chat, content_of
from pos_tags import POS_PATH, read_pos
from tags_scan import now, parse_response, read_jsonl

SCAN = os.path.join(WORK, "ucscan")
DECISIONS = os.path.join(SCAN, "decisions.tsv")

# 答えに使える値
VALUES = ("U", "C", "U,C", "C,U", "固", "-")

BATCH_TARGETS = 40
BATCH_WORDS = 20
MAX_TOKENS_BASE = 300
MAX_TOKENS_PER_WORD = 15
MAX_TOKENS_PER_TARGET = 10


def model_path(name):
    return os.path.join(SCAN, f"{name}.jsonl")


def load_answers(name):
    """{(見出し語, 訳語): {区分番号: 値}}。後の記録が優先。"""
    return {(r["word"], r["meaning"]): {int(k): v for k, v in r["values"].items()}
            for r in read_jsonl(model_path(name))}


def load_items(letters, words):
    """(見出し語, 訳語, 区分, 対象の区分番号 (1 から)) のリスト。対象のない見出しは除く。"""
    pos = dict(read_pos(POS_PATH))
    items = []
    for letter in letters:
        for _, word, meaning in read_src(letter):
            if words and word not in words:
                continue
            senses = split_senses(meaning)
            values = pos[word]
            if len(values) != len(senses):
                sys.exit(f"pos.tsv と区分の数が合わない: {word}")
            targets = [i for i, v in enumerate(values, 1) if v == "名"]
            if targets:
                items.append((word, meaning, senses, targets))
    return items


def make_batches(items):
    batches, batch, n = [], [], 0
    for item in items:
        k = len(item[3])
        if batch and (n + k > BATCH_TARGETS or len(batch) >= BATCH_WORDS):
            batches.append(batch)
            batch, n = [], 0
        batch.append(item)
        n += k
    if batch:
        batches.append(batch)
    return batches


def make_body(batch):
    lines = ["以下が入力です。"]
    for word, _, senses, targets in batch:
        lines += ["", f"## {word}"]
        lines += [f"{i}. {s}" for i, s in enumerate(senses, 1)]
        lines.append(f"対象: {', '.join(map(str, targets))}")
    return "\n".join(lines) + "\n"


def validate(targets, lines):
    """{区分番号: 値} か、エラー文字列を返す。"""
    if lines is None:
        return "返答に見出しがない"
    result = {}
    for line in lines:
        cols = [c.strip() for c in line.split("\t")]
        if len(cols) != 2:
            return f"形式が違う: {line}"
        num, value = cols[0].rstrip("."), cols[1].strip("《》").replace(" ", "").replace("》《", ",")
        if not num.isdigit() or int(num) not in targets:
            return f"番号が違う: {line}"
        if value not in VALUES:
            return f"値が違う: {line}"
        if int(num) in result:
            return f"番号が重なる: {line}"
        result[int(num)] = value
    if set(result) != set(targets):
        return f"答えのない区分: {sorted(set(targets) - set(result))}"
    return result


def tag_main(args):
    name = args.name or DEFAULT_NAMES[args.provider]
    prompt = load_prompt("ucscan")
    answers = load_answers(name)
    items = [it for it in load_items(parse_letters(args.letters), read_words(args.words))
             if (it[0], it[1]) not in answers or set(answers[(it[0], it[1])]) != set(it[3])]
    if args.limit:
        items = items[:args.limit]
    queue = make_batches(items)
    print(f"{name}: {len(items)} 見出し、{sum(len(it[3]) for it in items)} 区分、{len(queue)} 組",
          file=sys.stderr)
    if args.dry_run:
        if queue:
            print(prompt + make_body(queue[0]))
        return
    os.makedirs(SCAN, exist_ok=True)
    path = model_path(name)
    while queue:
        batch = queue.pop(0)
        max_tokens = (MAX_TOKENS_BASE + MAX_TOKENS_PER_WORD * len(batch)
                      + MAX_TOKENS_PER_TARGET * sum(len(it[3]) for it in batch))
        try:
            # temperature は指定しない (サーバーの既定値)。0 にすると繰り返しに入りやすい
            res = chat([{"role": "user", "content": prompt + make_body(batch)}],
                       provider=args.provider, model=args.model, host=args.host,
                       timeout=args.timeout, max_tokens=max_tokens)
        except Exception as e:
            raise CallError(e) from e
        truncated = res["choices"][0].get("finish_reason") == "length"
        parsed = {} if truncated else parse_response(content_of(res))
        failed = []
        with open(path, "a", encoding="utf-8") as f:
            for item in batch:
                word, meaning, _, targets = item
                result = "出力が上限で打ち切られた" if truncated else validate(targets, parsed.get(word))
                if isinstance(result, str):
                    print(f"  {word}: {result}", file=sys.stderr)
                    failed.append(item)
                    continue
                rec = {"word": word, "meaning": meaning, "values": result, "time": now()}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if failed and len(batch) > 1:
            queue = [[item] for item in failed] + queue  # 1 見出しずつ送り直す
        elif failed:
            print(f"  {failed[0][0]}: 失敗 (次の tag で再び送る)", file=sys.stderr)
        print(f"  残り {len(queue)} 組", file=sys.stderr)


def agreement(va, vb):
    if va == vb:
        return "同"
    if {va, vb} == {"U,C", "C,U"}:
        return "順が違う"
    if "-" in (va, vb):
        return "片方が -"
    if "固" in (va, vb):
        return "片方が 固"
    if set(va.split(",")) & set(vb.split(",")):
        return "一部が同じ"
    return "違う"


def compare_main(args):
    a, b = args.names
    ans_a, ans_b = load_answers(a), load_answers(b)
    rows, stats, values = [], collections.Counter(), collections.Counter()
    for word, meaning, senses, targets in load_items(LETTERS, None):
        ra, rb = ans_a.get((word, meaning)), ans_b.get((word, meaning))
        if ra is None or rb is None or set(ra) != set(targets) or set(rb) != set(targets):
            stats["答えが揃わない区分"] += len(targets)
            continue
        for num in targets:
            same = agreement(ra[num], rb[num])
            stats[same] += 1
            if same == "同":
                values[ra[num]] += 1
            rows.append((word, num, ra[num], rb[num], same, senses[num - 1]))
    path = os.path.join(SCAN, "compare.tsv")
    os.makedirs(SCAN, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\t".join(["見出し語", "区分", a, b, "一致", "区分の訳語"]) + "\n")
        for row in rows:
            f.write("\t".join(map(str, row)) + "\n")
    print(f"{path}: {dict(stats)}")
    print(f"一致した値: {dict(values)}")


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


def decide_main(args):
    answers = {n: load_answers(n) for n in args.names}
    items = {word: (meaning, senses, targets) for word, meaning, senses, targets in load_items(LETTERS, None)}
    text = open(args.file, encoding="utf-8").read() if args.file else sys.stdin.read()
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t")
        if len(cols) != 4:
            sys.exit(f"列の数が 4 でない: {line}")
        word, num, choice, reason = cols
        if word not in items or not num.isdigit() or int(num) not in items[word][2]:
            sys.exit(f"対象にない区分: {word} {num}")
        meaning, senses, _ = items[word]
        if choice in args.names:
            ans = answers[choice].get((word, meaning))
            if ans is None or int(num) not in ans:
                sys.exit(f"{choice} の答えがない: {word} {num}")
            value = ans[int(num)]
        elif choice == "保留":
            value = ""
        elif choice.startswith("人:") and choice[2:] in VALUES:
            choice, value = "人", choice[2:]
        else:
            sys.exit(f"採用が不正: {line}")
        out.append([word, senses[int(num) - 1], choice, value, reason, now()])
    os.makedirs(SCAN, exist_ok=True)
    new = not os.path.exists(DECISIONS)
    with open(DECISIONS, "a", encoding="utf-8") as f:
        if new:
            f.write("\t".join(["見出し語", "区分の訳語", "採用", "値", "理由", "時刻"]) + "\n")
        for row in out:
            f.write("\t".join(row) + "\n")
    print(f"記録した: {len(out)} 件 ({DECISIONS})")


def apply_main(args):
    decisions = load_decisions()
    pos = dict(read_pos(POS_PATH))
    stats, out = collections.Counter(), []
    for letter in LETTERS:
        for _, word, meaning in read_src(letter):
            values = list(pos.pop(word))
            for i, sense in enumerate(split_senses(meaning)):
                d = decisions.get((word, sense))
                if d is None or d["choice"] == "保留" or d["value"] == "-":
                    continue
                if values[i] != "名":
                    stats["名でない (当て済みなど)"] += 1
                    continue
                stats[f"名 → {d['value']}"] += 1
                values[i] = d["value"]
            out.append("\t".join([word] + values))
    if pos:
        sys.exit(f"src/ にない見出し (pos.tsv): {', '.join(list(pos)[:10])}")
    for key, n in sorted(stats.items(), key=lambda kv: -kv[1]):
        print(f"  {key}\t{n}")
    if args.write:
        with open(POS_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        print(f"書き出した: {POS_PATH}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("tag", help="ローカル LLM に名詞の区分の《U》《C》を答えさせる")
    p.add_argument("--provider", choices=PROVIDERS, default="strata")
    p.add_argument("--model", help="モデル名 (省略時は provider ごとの既定)")
    p.add_argument("--host", help="[http://]host[:port] (STRATA_HOST / OLLAMA_HOST より優先)")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--name", help="記録の名前 (既定: strata→qwen, ollama→gemma)")
    p.add_argument("--letters", help="対象の文字 (例: a-c,x)。省略時は a〜z")
    p.add_argument("--words", help="対象の見出し語を 1 行 1 語で書いたファイル")
    p.add_argument("--limit", type=int, help="処理する見出しの上限")
    p.add_argument("--dry-run", action="store_true", help="対象の数と最初のリクエストを表示して終了")
    p.set_defaults(func=tag_main)

    p = sub.add_parser("compare", help="2 つのモデルの答えを突き合わせる")
    p.add_argument("--names", nargs=2, default=["qwen", "gemma"])
    p.set_defaults(func=compare_main)

    p = sub.add_parser("decide", help="採否を work/ucscan/decisions.tsv に記録する")
    p.add_argument("--names", nargs=2, default=["qwen", "gemma"])
    p.add_argument("--file", help="入力のファイル (省略時は標準入力)")
    p.set_defaults(func=decide_main)

    p = sub.add_parser("apply", help="採否の記録の値を pos.tsv に当てる")
    p.add_argument("--write", action="store_true", help="pos.tsv を書き換える (省略時は集計だけ)")
    p.set_defaults(func=apply_main)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
