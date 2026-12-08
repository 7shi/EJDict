"""tags.tsv の品詞以外のタグの付け漏れを、ローカル LLM で src/ の全体から探す (標準ライブラリのみ)。

tags_survey.py・tags_fix.py の機械的な規則では拾えない漏れの候補を集める。区分の訳語の文が
ラベル (米・英・俗・話・文・古・まれ・差別表現・法・略) に当たることを示しているのに、タグが付いて
いない区分を答えさせる。見出し語の知識だけによる判断は求めない。《U》《C》は対象にしない
(名詞の大半に付いていないので、別の段階で扱う)。

サブコマンド (リポジトリの最上位で python3 tools/text-fixes/scripts/tags_scan.py <サブコマンド> ...):
  tag      見出しを区分の数でまとめて送り、答えを work/tagscan/<モデル>.jsonl に足す。
           答えの記録がある見出し (訳語が同じもの) は送らない
  compare  2 つのモデルの答えを突き合わせ、work/tagscan/compare.tsv に書き出す
           (見出し語, 区分番号, タグ, 一致, A の根拠, B の根拠, 区分の訳語)。
           すでにそのタグがある区分 (tags_fix.py の規則と tag.tsv を当てた後) の答えは除く

LLM のプロンプトは PROMPT.md の「## tagscan」の節。
"""

import argparse
import collections
import datetime
import json
import os
import re
import sys

from common import (DEFAULT_NAMES, LETTERS, WORK, CallError, load_prompt, parse_letters, read_src,
                    read_words, split_senses)
from llm import PROVIDERS, chat, content_of
from pos_tags import POS_PATH, read_pos
from tags_fix import fix_sense, read_combined, read_tag

SCAN = os.path.join(WORK, "tagscan")

# 答えに使えるタグ
TAGS = ["米", "英", "俗", "話", "文", "古", "まれ", "差別表現", "法", "略"]

# すでに付いているとみなすタグの書き方: 《米》のほか、《おもに米》《米・英話》のような組み合わせ
LABEL = "(?:" + "|".join(sorted(TAGS, key=len, reverse=True)) + ")"
LABELS = re.compile(rf"《((?:おもに|主に|時に|しばしば|通例|まれに)?{LABEL}(?:・?{LABEL})*)》")

BATCH_SENSES = 40
BATCH_WORDS = 20
MAX_TOKENS_BASE = 300
MAX_TOKENS_PER_WORD = 40


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def model_path(name):
    return os.path.join(SCAN, f"{name}.jsonl")


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_answers(name):
    """{(見出し語, 訳語): (答えのリスト, 時刻)}。後の記録が優先。"""
    return {(r["word"], r["meaning"]): (r["tags"], r["time"]) for r in read_jsonl(model_path(name))}


def has_tag(sense, tag):
    return any(tag in re.findall(LABEL, m[1]) for m in LABELS.finditer(sense))


def make_batches(items):
    batches, batch, n = [], [], 0
    for item in items:
        k = len(item[2])
        if batch and (n + k > BATCH_SENSES or len(batch) >= BATCH_WORDS):
            batches.append(batch)
            batch, n = [], 0
        batch.append(item)
        n += k
    if batch:
        batches.append(batch)
    return batches


def make_body(batch):
    lines = ["以下が入力です。"]
    for word, _, senses in batch:
        lines += ["", f"## {word}"]
        lines += [f"{i}. {s}" for i, s in enumerate(senses, 1)]
    return "\n".join(lines) + "\n"


def parse_response(text):
    """返答を {見出し語: [行のリスト]} にする (同じ見出し語は最初のもの)。"""
    result, current = {}, None
    for line in text.splitlines():
        line = line.rstrip("\r")
        if line.startswith("```"):
            continue
        if line.startswith("## "):
            word = line[3:].strip()
            current = None if word in result else result.setdefault(word, [])
        elif line.strip() and current is not None:
            current.append(line.strip())
    return result


def validate(senses, lines):
    """[[番号, タグ, 根拠]] か、エラー文字列を返す。"""
    if lines is None:
        return "返答に見出しがない"
    if lines == ["なし"]:
        return []
    result = []
    for line in lines:
        cols = [c.strip() for c in line.split("\t")]
        if len(cols) < 2:
            return f"形式が違う: {line}"
        num, tag = cols[0].rstrip("."), cols[1].strip("《》")
        if not num.isdigit() or not 1 <= int(num) <= len(senses):
            return f"番号が違う: {line}"
        if tag not in TAGS:
            return f"タグが違う: {line}"
        result.append([int(num), tag, cols[2] if len(cols) > 2 else ""])
    return result


def load_items(letters, words):
    items = []
    for letter in letters:
        for _, word, meaning in read_src(letter):
            if words and word not in words:
                continue
            items.append((word, meaning, split_senses(meaning)))
    return items


def tag_main(args):
    name = args.name or DEFAULT_NAMES[args.provider]
    prompt = load_prompt("tagscan")
    answers = load_answers(name)
    items = [it for it in load_items(parse_letters(args.letters), read_words(args.words))
             if (it[0], it[1]) not in answers]
    if args.limit:
        items = items[:args.limit]
    queue = make_batches(items)
    print(f"{name}: {len(items)} 見出し、{sum(len(it[2]) for it in items)} 区分、{len(queue)} 組",
          file=sys.stderr)
    if args.dry_run:
        if queue:
            print(prompt + make_body(queue[0]))
        return
    os.makedirs(SCAN, exist_ok=True)
    path = model_path(name)
    while queue:
        batch = queue.pop(0)
        max_tokens = MAX_TOKENS_BASE + MAX_TOKENS_PER_WORD * len(batch)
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
                word, meaning, senses = item
                result = "出力が上限で打ち切られた" if truncated else validate(senses, parsed.get(word))
                if isinstance(result, str):
                    print(f"  {word}: {result}", file=sys.stderr)
                    failed.append(item)
                    continue
                rec = {"word": word, "meaning": meaning, "tags": result, "time": now()}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if failed and len(batch) > 1:
            queue = [[item] for item in failed] + queue  # 1 見出しずつ送り直す
        elif failed:
            print(f"  {failed[0][0]}: 失敗 (次の tag で再び送る)", file=sys.stderr)
        print(f"  残り {len(queue)} 組", file=sys.stderr)


def compare_main(args):
    a, b = args.names
    ans_a, ans_b = load_answers(a), load_answers(b)
    rows, stats = [], collections.Counter()
    recorded, combined, pos = read_tag(), read_combined(), dict(read_pos(POS_PATH))
    for word, meaning, senses in load_items(LETTERS, None):
        ra, rb = ans_a.get((word, meaning)), ans_b.get((word, meaning))
        if ra is None or rb is None:
            stats["答えが揃わない見出し"] += 1
            continue
        found = collections.defaultdict(dict)
        for name, (tags, _) in ((a, ra), (b, rb)):
            for num, tag, evidence in tags:
                found[(num, tag)].setdefault(name, evidence)
        for (num, tag), ev in sorted(found.items()):
            sense = senses[num - 1]
            # tags_fix.py の規則と tag.tsv を当てた後の区分で見る
            done = fix_sense(word, sense, pos[word][num - 1], recorded.get(word, [[]] * num)[num - 1],
                             combined, collections.Counter())
            if has_tag(done, tag):
                stats["タグがすでにある"] += 1
                continue
            same = "同" if len(ev) == 2 else (a if a in ev else b)
            stats[same] += 1
            rows.append((word, num, tag, same, ev.get(a, ""), ev.get(b, ""), sense))
    path = os.path.join(SCAN, "compare.tsv")
    os.makedirs(SCAN, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\t".join(["見出し語", "区分", "タグ", "一致", f"{a} の根拠", f"{b} の根拠", "区分の訳語"]) + "\n")
        for row in rows:
            f.write("\t".join(map(str, row)) + "\n")
    tag_count = collections.Counter((r[2], r[3]) for r in rows)
    print(f"{path}: {dict(stats)}")
    for tag in TAGS:
        counts = {k: tag_count[(tag, k)] for k in ("同", a, b) if tag_count[(tag, k)]}
        if counts:
            print(f"  {tag}\t{counts}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("tag", help="ローカル LLM にタグの付け漏れを探させる")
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

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
