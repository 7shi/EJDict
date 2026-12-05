"""ejdict-hand の訳語の意味区分ごとに品詞を付ける (標準ライブラリのみ)。

サブコマンド (リポジトリの最上位で python3 tools/text-fixes/scripts/pos.py <サブコマンド> ...):
  tag  ローカル LLM に区分ごとの品詞を付けさせ、work/<モデル>/tag/<文字>.jsonl に保存する。
       訳語を区分ごとの番号付きの箇条書きにして送る。誤りのある区分には、誤りの種類と修正案も
       その場で書かせる (なぜ直すのかが分かる状態で案を出させるため)
  compare  2 つのモデルの tag の記録を突き合わせ、work/compare/<A>-<B>/ に書き出す
       pos.tsv     品詞の食い違った区分 (見出し語, 区分, A の記号, B の記号, 区分の訳語)
       issues.tsv  どちらかが指摘した区分 (見出し語, 区分, 一致, 区分の訳語,
                   A の種類, A の修正案, A の分けた後の記号, B の同じ 3 列)
       一致は 同 (種類と修正案が同じ)、案違 (種類は同じで修正案が違う)、種違 (種類が違う)、
       A のみ、B のみ。修正案は削除が「（削除）」、修正案のないものが「（保留）」
       src/ の今の訳語と両方の記録の訳語が同じ行だけを対象にする。
       採否の記録のある区分は除く
  decide  採否を work/pos-decisions.tsv に記録する。1 行 1 件で、標準入力 (または --file) から
       「見出し語<TAB>区分番号<TAB>対象<TAB>採用<TAB>理由」を読む。
       対象は 品詞 か 指摘。採用はモデルの名前 (その答えを採る)、却下 (指摘を採らない)、
       保留 (決めずに残す)、人:値 (人が決めた値)、規則:値 (方針を規則として当てた値)

採否の記録 (work/pos-decisions.tsv) は 1 行 1 件:
  見出し語, 区分の訳語, 対象, 採用, 値, 理由
  区分は訳語で照合するので、src/ の訳語が変わった区分には当たらない。同じ組は後の行が優先。
  値は、品詞なら記号、指摘なら採った修正案 (削除は「（削除）」、却下・保留は空)。
  Claude はモデルの答えから選ぶだけで、値を書かない (人・規則の値は人が決めた方針による)

区分の分け方、src/ の読み込み、プロンプトの読み込みは common.py にある (check.py と共通)。
LLM のプロンプトは PROMPT.md の、サブコマンドと同じ名前の節。

tag の記録は 1 行 1 見出し:
  {"word": 見出し語, "meaning": 訳語, "pos": [記号...], "issues": [[区分, 種類, 修正案], ...]}
  記号は品詞の記号 1 つ、「,」で繋いだ 2 つ、- (品詞を付けない)、? (決められない) のどれか。
  修正案は区分を直した後の文 (「 / 」で分けたものを含む)。区分の削除は null。
  区分を分けた指摘 (SPLIT_KINDS) は 4 要素目に分けた後の記号のリストを持つ。
  修正案を書けなかった指摘 (「（保留）」) は [区分, 種類] の 2 要素。
  修正案が検査に通らないまま送り直しの回数を使い切った指摘は (保留) にし、
  理由を "rejected": [[区分, 理由], ...] に残す (品詞は捨てない)。
  失敗した見出しは {"word", "meaning", "error"}。
見出し語と訳語の組で照合し、記録のある見出しは飛ばす。途中で止めても続きから再開でき、
src/ の訳語が変わった行だけが改めて対象になる。

使い方:
  STRATA_HOST=host python3 tools/text-fixes/scripts/pos.py tag --provider strata --words 語.txt
  OLLAMA_HOST=host python3 tools/text-fixes/scripts/pos.py tag --provider ollama --letters a-c
"""

import argparse
import json
import os
import sys
import time

from common import (DEFAULT_NAMES, KINDS, WORK, CallError, load_prompt, parse_letters,
                   read_src, read_words, split_senses)
from llm import PROVIDERS, chat, content_of

POS = "名代形副他自前接間冠助縮略"
NO_POS = "-"
UNDECIDED = "?"
DELETE = "（削除）"
HOLD = "（保留）"

# 区切り直すだけの種類。修正案は、区切りの記号と空白を除けば元の区分と同じ文字の並びになる
SPLIT_KINDS = ("品詞の混在", "他自の混在", "区切りの不足")
SPLIT_CHARS = set(" \u3000/,;・、，；")
# 修正案に書かせない説明の印
NOTE_MARKS = ("※", "注:", "注：")

# tag で報告させる誤りの種類。品詞の区切りに関わるものを先に置く。
# 括弧の対応は check.py で機械的に検出でき、見出し語の綴りは区分の誤りではないので除く
TAG_KINDS = {
    "品詞の混在": "1 つの区分に品詞の違う訳語が並んでいる",
    "他自の混在": "1 つの区分に他動詞の訳語と自動詞の訳語が並んでいる",
    "参照の誤り": "「=X」の参照先が見出し語自身か、存在しない語",
    **{k: v for k, v in KINDS.items() if k not in ("括弧", "括弧の巻き込み", "見出し語の綴りの誤り")},
}

# 出力の上限 (トークン)。繰り返しに入って止まらなくなるのを打ち切る。
# 区分の行は 5 トークン前後。修正案は元の区分と同じくらいの長さなので、訳語の文字数の 2 倍を足す
MAX_TOKENS_BASE = 300
MAX_TOKENS_PER_SENSE = 20
MAX_TOKENS_PER_CHAR = 2


def valid_symbol(sym):
    if sym in (NO_POS, UNDECIDED):
        return True
    parts = sym.split(",")
    return len(parts) <= 2 and len(set(parts)) == len(parts) and all(p in POS for p in parts)


def strip_split(text):
    return "".join(c for c in text if c not in SPLIT_CHARS)


def normalize(text):
    return "".join(c for c in text if c not in "『』 \u3000")


def check_fix(sense, kind, fix, split_pos=None):
    """修正案の問題を文字列で返す (問題がなければ None)。split_pos は分けた後の記号の列。"""
    if any(m in fix for m in NOTE_MARKS):
        return "修正案に説明が入っている"
    if fix == sense:
        return "修正案が元の区分と同じ"
    if kind not in SPLIT_KINDS:
        return None
    if strip_split(fix) != strip_split(sense):
        return "区切り直しの修正案で訳語が変わっている"
    parts = fix.split(" / ")
    if split_pos is None:
        return "分けた後の記号がない"
    if len(split_pos) != len(parts):
        return f"分けた後の記号の数が違う ({len(split_pos)}/{len(parts)})"
    if not all(valid_symbol(x) for x in split_pos):
        return "分けた後の記号が不正"
    syms = [set(x.split(",")) for x in split_pos]
    if kind == "品詞の混在" and len({frozenset(x) for x in syms}) < 2:
        return "分けた後の品詞が同じ"
    if kind == "他自の混在" and not (any("他" in x for x in syms) and any("自" in x for x in syms)):
        return "分けた後に他と自の両方がない"
    return None


def check_deletions(senses, issues):
    """削除の指摘を検査し、{区分: 理由} を返す。"""
    errors = {}
    fixes = {it[0]: it[2] for it in issues if len(it) > 2 and it[2]}
    for it in issues:
        if len(it) < 3 or it[2] is not None:
            continue
        i, kind = it[0], it[1]
        sense = senses[i - 1]
        if kind == "重複":
            if not any(normalize(s) == normalize(sense) for j, s in enumerate(senses, 1) if j < i):
                errors[i] = "重複の削除だが、同じ訳語の区分が前にない"
        elif kind == "区切りの過剰":
            if not any(normalize(sense) in normalize(fixes.get(j, "")) for j in (i - 1, i + 1)):
                errors[i] = "区切りの過剰の削除だが、隣の区分の修正案につないでいない"
    return errors


def make_body(batch):
    lines = ["誤りの種類:"]
    lines += [f"- {kind}: {desc}" for kind, desc in TAG_KINDS.items()]
    lines += ["", "以下が入力です。"]
    for word, senses in batch:
        lines += ["", f"## {word}"] + [f"{i}. {s}" for i, s in enumerate(senses, 1)]
    return "\n".join(lines) + "\n"


def parse_response(text):
    """返答を {見出し語: [[列...], ...]} にする (同じ見出し語は最初のもの)。"""
    result, current = {}, None
    for line in text.splitlines():
        line = line.rstrip("\r")
        if line.startswith("```"):
            continue
        if line.startswith("## "):
            word = line[3:].strip()
            current = None if word in result else result.setdefault(word, [])
        elif line.strip() and current is not None:
            current.append([c.strip() for c in line.split("\t")])
    return result


def validate(senses, rows):
    """1 見出し分の行を検査する。

    品詞の行の形が崩れていればエラー文字列を返す。そうでなければ (pos, issues, rejected) を返す。
    rejected は検査に通らなかった指摘で、[区分, 種類, 理由] のリスト (issues には入れない)。
    """
    if len(rows) != len(senses):
        return f"区分の数が違う ({len(rows)}/{len(senses)})"
    pos, issues, rejected = [], [], []
    for i, (sense, cols) in enumerate(zip(senses, rows), 1):
        while len(cols) > 2 and not cols[-1]:  # 末尾の空の列
            cols = cols[:-1]
        if len(cols) not in (2, 4, 5):
            return f"列の数が 2, 4, 5 のどれでもない: {cols}"
        if cols[0].rstrip(".") != str(i):
            return f"番号が違う: {cols}"
        if not valid_symbol(cols[1]):
            return f"記号が不正: {cols}"
        pos.append(cols[1])
        if len(cols) == 2:
            continue
        kind, fix = cols[2], cols[3]
        split_pos = [x.strip() for x in cols[4].split("/")] if len(cols) == 5 else None
        if kind not in TAG_KINDS:
            rejected.append([i, kind, f"種類が不正: {cols}"])
        elif not fix:
            rejected.append([i, kind, f"修正案がない: {cols}"])
        elif fix == HOLD:
            issues.append([i, kind])
        elif fix == DELETE:
            issues.append([i, kind, None])
        elif err := check_fix(sense, kind, fix, split_pos):
            rejected.append([i, kind, f"{err}: {cols}"])
        else:
            issues.append([i, kind, fix, split_pos] if kind in SPLIT_KINDS else [i, kind, fix])
    errors = check_deletions(senses, issues)
    if errors:
        rejected += [[it[0], it[1], errors[it[0]]] for it in issues if it[0] in errors]
        issues = [it for it in issues if it[0] not in errors]
    return pos, issues, rejected


def better(a, b):
    """2 つの結果のうち良い方 (失敗より成功、検査に通らない指摘の少ない方)。"""
    if isinstance(a, str):
        return b
    if isinstance(b, str):
        return a
    return b if len(b[2]) < len(a[2]) else a


def tag_batch(batch, prompt, args):
    """batch を送り、{見出し語: (pos, issues) またはエラー文字列} を返す。通信の失敗は CallError。"""
    n_senses = sum(len(s) for _, s in batch)
    n_chars = sum(len(x) for _, s in batch for x in s)
    max_tokens = MAX_TOKENS_BASE + MAX_TOKENS_PER_SENSE * n_senses + MAX_TOKENS_PER_CHAR * n_chars
    try:
        # temperature は指定しない (サーバーの既定値)。0 にすると繰り返しに入りやすい
        res = chat([{"role": "user", "content": prompt + make_body(batch)}],
                   provider=args.provider, model=args.model, host=args.host,
                   timeout=args.timeout, max_tokens=max_tokens)
    except Exception as e:
        # 通信の失敗はデータの問題ではないので記録せずに止める (再実行で続きから)
        raise CallError(e) from e
    if res["choices"][0].get("finish_reason") == "length":
        # 打ち切られた組は全体を失敗にする (1 見出しずつ送り直される)
        return {word: f"出力が上限 ({max_tokens}) で打ち切られた" for word, _ in batch}
    parsed = parse_response(content_of(res))
    result = {}
    for word, senses in batch:
        rows = parsed.get(word)
        result[word] = "返答に見出しがない" if rows is None else validate(senses, rows)
    return result


def make_batches(items, max_senses, max_lines):
    batch, n = [], 0
    for item in items:
        k = len(item[1])
        if batch and (n + k > max_senses or len(batch) >= max_lines):
            yield batch
            batch, n = [], 0
        batch.append(item)
        n += k
    if batch:
        yield batch


def load_tagged(path):
    """記録を {(見出し語, 訳語): 記録} で返す。同じ組は後の記録が優先。"""
    done = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                done[(rec["word"], rec["meaning"])] = rec
    return done


def compact(path, letter, done):
    """src/ の今の行に対応する記録だけを src/ の順に書き直す。"""
    recs = [done[k] for _, w, m in read_src(letter) if (k := (w, m)) in done]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def tag_main(args):
    prompt = load_prompt("tag")
    words = read_words(args.words)
    outdir = os.path.join(WORK, args.name or DEFAULT_NAMES[args.provider], "tag")
    os.makedirs(outdir, exist_ok=True)
    remaining = args.limit
    n_err = 0
    try:
        for letter in parse_letters(args.letters):
            path = os.path.join(outdir, f"{letter}.jsonl")
            done = load_tagged(path)
            todo = [(w, m) for _, w, m in read_src(letter)
                    if (words is None or w in words) and "error" in done.get((w, m), {"error": ""})]
            if remaining is not None:
                todo = todo[:remaining]
                remaining -= len(todo)
            if not todo:
                continue
            if args.dry_run:
                print(f"{letter}: 対象 {len(todo)} 語", file=sys.stderr)
                items = [(w, split_senses(m)) for w, m in todo]
                print(prompt + make_body(next(make_batches(items, args.batch_senses, args.batch_lines))))
                return
            try:
                n_err += tag_letter(args, prompt, path, letter, done, todo)
            finally:
                compact(path, letter, done)
            if remaining == 0:
                break
    except CallError as e:
        print(f"呼び出しの失敗で中断: {e.__cause__}", file=sys.stderr)
        sys.exit(2)
    sys.exit(1 if n_err else 0)


def tag_letter(args, prompt, path, letter, done, todo):
    """1 文字分を処理し、失敗した見出しの数を返す。"""
    meanings = dict(todo)
    items = [(w, split_senses(m)) for w, m in todo]
    n_ok = n_err = n_found = n_rej = 0
    t0 = time.time()
    with open(path, "a", encoding="utf-8") as out:
        for batch in make_batches(items, args.batch_senses, args.batch_lines):
            results = tag_batch(batch, prompt, args)
            for word, senses in batch:
                result = results[word]
                for _ in range(args.retries):
                    if not isinstance(result, str) and not result[2]:
                        break
                    result = better(result, tag_batch([(word, senses)], prompt, args)[word])
                rec = {"word": word, "meaning": meanings[word]}
                if isinstance(result, str):
                    rec["error"] = result
                    n_err += 1
                    print(f"  失敗: {word}: {result}", file=sys.stderr)
                else:
                    rec["pos"], issues, rejected = result
                    # 検査に通らなかった指摘は、修正案を捨てて (保留) にする
                    rec["issues"] = sorted(issues + [[i, kind] for i, kind, _ in rejected], key=lambda x: x[0])
                    if rejected:
                        rec["rejected"] = [[i, reason] for i, _, reason in rejected]
                        n_rej += 1
                        print(f"  修正案を保留: {word}: {rejected[0][2]}", file=sys.stderr)
                    n_ok += 1
                    n_found += bool(rec["issues"])
                done[(word, rec["meaning"])] = rec
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                out.flush()
            print(f"{letter}: {n_ok + n_err}/{len(items)} (指摘あり {n_found}, 保留 {n_rej}, 失敗 {n_err}) "
                  f"{time.time() - t0:.0f}s", file=sys.stderr, flush=True)
    return n_err


DECISIONS = os.path.join(WORK, "pos-decisions.tsv")
TARGETS = ("品詞", "指摘")


def load_decisions():
    """{(見出し語, 区分の訳語, 対象): [採用, 値, 理由]} を返す。"""
    result = {}
    if os.path.exists(DECISIONS):
        with open(DECISIONS, encoding="utf-8") as f:
            for line in f:
                cols = line.rstrip("\n").split("\t")
                result[tuple(cols[:3])] = cols[3:]
    return result


def load_records(name, letters, words):
    """{(文字, 見出し語): 記録} を src/ の順に返す (src/ の今の訳語と同じ記録だけ)。"""
    result = {}
    for letter in letters:
        done = load_tagged(os.path.join(WORK, name, "tag", f"{letter}.jsonl"))
        for _, w, m in read_src(letter):
            if (words is None or w in words) and (rec := done.get((w, m))) and "pos" in rec:
                result[(letter, w)] = rec
    return result


def issue_cols(issue):
    """指摘を [種類, 修正案, 分けた後の記号] の 3 列にする。指摘がなければ空の 3 列。"""
    if issue is None:
        return ["", "", ""]
    fix = HOLD if len(issue) < 3 else DELETE if issue[2] is None else issue[2]
    split = " / ".join(issue[3]) if len(issue) > 3 else ""
    return [issue[1], fix, split]


def issue_match(a, b):
    if a is None or b is None:
        return "A のみ" if b is None else "B のみ"
    if a[1] != b[1]:
        return "種違"
    return "同" if issue_cols(a) == issue_cols(b) else "案違"


def compare_main(args):
    letters = parse_letters(args.letters)
    words = read_words(args.words)
    a = load_records(args.a, letters, words)
    b = load_records(args.b, letters, words)
    outdir = os.path.join(WORK, "compare", f"{args.a}-{args.b}")
    os.makedirs(outdir, exist_ok=True)
    n_heads = n_senses = n_agree = 0
    pos_rows, issue_rows = [], []
    matches = {}
    decided = load_decisions()
    n_decided = 0
    for key, ra in a.items():
        if (rb := b.get(key)) is None:
            continue
        word = key[1]
        senses = split_senses(ra["meaning"])
        n_heads += 1
        for i, (sa, sb) in enumerate(zip(ra["pos"], rb["pos"]), 1):
            n_senses += 1
            if sa == sb:
                n_agree += 1
            elif (word, senses[i - 1], "品詞") in decided:
                n_decided += 1
            else:
                pos_rows.append([word, str(i), sa, sb, senses[i - 1]])
        ia = {it[0]: it for it in ra["issues"]}
        ib = {it[0]: it for it in rb["issues"]}
        for i in sorted(ia.keys() | ib.keys()):
            if (word, senses[i - 1], "指摘") in decided:
                n_decided += 1
                continue
            m = issue_match(ia.get(i), ib.get(i))
            matches[m] = matches.get(m, 0) + 1
            issue_rows.append([word, str(i), m, senses[i - 1]]
                              + issue_cols(ia.get(i)) + issue_cols(ib.get(i)))
    for fname, rows in (("pos.tsv", pos_rows), ("issues.tsv", issue_rows)):
        with open(os.path.join(outdir, fname), "w", encoding="utf-8") as f:
            for row in rows:
                f.write("\t".join(row) + "\n")
    print(f"見出し {n_heads} (A のみ {len(a.keys() - b.keys())}, B のみ {len(b.keys() - a.keys())})",
          file=sys.stderr)
    if n_senses:
        print(f"品詞: {n_senses} 区分中 {n_agree} 一致 ({100 * n_agree / n_senses:.1f}%)、"
              f"{len(pos_rows)} 食い違い", file=sys.stderr)
    print("指摘: " + ", ".join(f"{k} {v}" for k, v in matches.items()) if matches else "指摘: なし",
          file=sys.stderr)
    print(f"採否の記録で除いたもの: {n_decided}", file=sys.stderr)
    print(f"出力: {outdir}", file=sys.stderr)


def decide_value(target, choice, ra, rb, args, i):
    """採用から値を求める。不正なら ValueError。"""
    if choice in ("却下", "保留"):
        if choice == "却下" and target == "品詞":
            raise ValueError("品詞に却下は使えない")
        return ""
    for prefix in ("人:", "規則:"):
        if choice.startswith(prefix):
            value = choice[len(prefix):]
            if target == "品詞" and not valid_symbol(value):
                raise ValueError(f"記号が不正: {value}")
            if not value:
                raise ValueError("値がない")
            return value
    recs = {args.a: ra, args.b: rb}
    if choice not in recs:
        raise ValueError(f"採用が不正: {choice}")
    rec = recs[choice]
    if rec is None:
        raise ValueError(f"{choice} の記録がない")
    if target == "品詞":
        return rec["pos"][i - 1]
    issue = next((it for it in rec["issues"] if it[0] == i), None)
    if issue is None:
        raise ValueError(f"{choice} はこの区分を指摘していない")
    if len(issue) < 3:
        raise ValueError(f"{choice} の指摘には修正案がない")
    return DELETE if issue[2] is None else issue[2]


def decide_main(args):
    f = open(args.file, encoding="utf-8") if args.file else sys.stdin
    lines = [line.rstrip("\n") for line in f if line.strip()]
    src = {w: (letter, m) for letter in parse_letters(None) for _, w, m in read_src(letter)}
    out, n_err = [], 0
    for line in lines:
        cols = line.split("\t")
        try:
            if len(cols) != 5:
                raise ValueError("列の数が 5 でない")
            word, num, target, choice, reason = cols
            if target not in TARGETS:
                raise ValueError(f"対象が不正: {target}")
            if word not in src:
                raise ValueError("見出し語が src/ にない")
            letter, meaning = src[word]
            senses = split_senses(meaning)
            i = int(num)
            if not 1 <= i <= len(senses):
                raise ValueError(f"区分番号が範囲外 (1〜{len(senses)})")
            ra = load_tagged(os.path.join(WORK, args.a, "tag", f"{letter}.jsonl")).get((word, meaning))
            rb = load_tagged(os.path.join(WORK, args.b, "tag", f"{letter}.jsonl")).get((word, meaning))
            value = decide_value(target, choice, ra, rb, args, i)
            out.append([word, senses[i - 1], target, choice, value, reason])
        except ValueError as e:
            n_err += 1
            print(f"エラー: {e}: {line}", file=sys.stderr)
    if n_err:
        print(f"{n_err} 件のエラーがあるので、記録しない", file=sys.stderr)
        sys.exit(1)
    with open(DECISIONS, "a", encoding="utf-8") as f:
        for row in out:
            f.write("\t".join(row) + "\n")
    print(f"{len(out)} 件を記録した: {DECISIONS}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("tag", help="ローカル LLM に区分ごとの品詞を付けさせる")
    p.add_argument("--provider", choices=PROVIDERS, default="strata")
    p.add_argument("--model", help="モデル名 (省略時は provider ごとの既定)")
    p.add_argument("--host", help="[http://]host[:port] (STRATA_HOST / OLLAMA_HOST より優先)")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--name", help="結果のディレクトリ名 (既定: strata→qwen, ollama→gemma)")
    p.add_argument("--retries", type=int, default=2, help="失敗した見出しを単独で送り直す回数")
    p.add_argument("--limit", type=int, help="処理する見出しの上限")
    p.add_argument("--dry-run", action="store_true", help="対象の数と最初のリクエストを表示して終了")
    p.add_argument("--words", help="対象の見出し語を 1 行 1 語で書いたファイル")
    p.add_argument("--letters", help="対象の文字 (例: a-c,x)。省略時は a〜z")
    p.add_argument("--batch-senses", type=int, default=40, help="1 回に送る区分数の目安")
    p.add_argument("--batch-lines", type=int, default=20, help="1 回に送る見出しの上限")
    p.set_defaults(func=tag_main)

    p = sub.add_parser("compare", help="2 つのモデルの tag の記録を突き合わせる")
    p.add_argument("--a", default="qwen", help="1 つ目の結果のディレクトリ名 (既定: qwen)")
    p.add_argument("--b", default="gemma", help="2 つ目の結果のディレクトリ名 (既定: gemma)")
    p.add_argument("--words", help="対象の見出し語を 1 行 1 語で書いたファイル")
    p.add_argument("--letters", help="対象の文字 (例: a-c,x)。省略時は a〜z")
    p.set_defaults(func=compare_main)

    p = sub.add_parser("decide", help="採否を記録する")
    p.add_argument("--a", default="qwen", help="1 つ目の結果のディレクトリ名 (既定: qwen)")
    p.add_argument("--b", default="gemma", help="2 つ目の結果のディレクトリ名 (既定: gemma)")
    p.add_argument("--file", help="採否を書いたファイル (省略時は標準入力)")
    p.set_defaults(func=decide_main)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
