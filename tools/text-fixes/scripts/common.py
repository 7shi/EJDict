"""text-fixes のスクリプトに共通の定義 (標準ライブラリのみ)。

src/ の読み込み、訳語の意味区分への分割、誤りの種類、PROMPT.md の読み込みなど。
"""

import os
import re
import sys

# スクリプトは tools/text-fixes/scripts/ にあり、データは tools/text-fixes/ に置く
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(HERE))
WORK = os.path.join(HERE, "work")
PROMPTS = os.path.join(HERE, "PROMPT.md")
SRC = os.path.join(ROOT, "src")
LETTERS = "abcdefghijklmnopqrstuvwxyz"

PAIRS = {
    "(": ")", "[": "]", "{": "}", "（": "）", "【": "】", "『": "』", "《": "》",
    "「": "」", "〔": "〕", "〖": "〗", "〈": "〉", "｛": "｝",
}

CLOSES = {c: o for o, c in PAIRS.items()}

SEP = " / "


# 誤りの種類と説明 (説明は修正案を出させるプロンプトに使う)。順序は、複数の種類がある見出し語の主な種類を決める優先順
KINDS = {
    "区切りの過剰": "用法の注記や訳語の一部だけが、「 / 」で切り離されて 1 つの区分になっている",
    "括弧の巻き込み": "閉じていない括弧が、後の区分を巻き込んでいる",
    "訳語と見出し語の不一致": "訳語の品詞や内容が見出し語と合わない",
    "区切りの不足": "別の語義が「・」や空白などでつながり、「 / 」で区切られていない",
    "括弧": "括弧の対応が崩れている",
    "重複": "同じ訳語の区分が重複している",
    "誤字": "誤字・脱字がある",
    "文法": "助詞の誤りなど、文法の誤りがある",
    "書式": "先頭・末尾の「・」、末尾のピリオド、『』の中の読点、「…を」の「…」の抜けなど、書き方の誤りがある",
    "取り違え": "別の語の訳語が入っている",
    "注釈の混入": "辞書の訳語でない説明文や感想が入っている",
    "見出し語の綴りの誤り": "見出し語の綴りが誤っている",
    "欠落": "訳語が抜けている、または途中で切れている (注記や構文の表示だけが残り、対応する訳語がない区分を含む)",
}

DEFAULT_NAMES = {"strata": "qwen", "ollama": "gemma"}


def is_balanced(text):
    """括弧が正しく対応していれば True。"""
    stack = []
    for ch in text:
        if ch in PAIRS:
            stack.append(ch)
        elif ch in CLOSES:
            if not stack or stack[-1] != CLOSES[ch]:
                return False
            stack.pop()
    return not stack


def split_naive(meaning):
    return meaning.split(SEP)


def split_senses(meaning):
    """訳語を意味区分のリストに分割する。"""
    if not is_balanced(meaning):
        return split_naive(meaning)
    senses, depth, start, i = [], 0, 0, 0
    while i < len(meaning):
        ch = meaning[i]
        if ch in PAIRS:
            depth += 1
        elif ch in CLOSES:
            depth -= 1
        elif depth == 0 and meaning.startswith(SEP, i):
            senses.append(meaning[start:i])
            i += len(SEP)
            start = i
            continue
        i += 1
    senses.append(meaning[start:])
    return senses


def read_src(letter):
    """src/<letter>.txt の (行番号, 見出し語, 訳語) を順に返す。"""
    path = os.path.join(SRC, f"{letter}.txt")
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            word, _, meaning = line.partition("\t")
            yield lineno, word, meaning


def parse_letters(spec):
    """"a-c,x" のような指定を文字のリストにする。省略時は a〜z。"""
    if not spec:
        return list(LETTERS)
    result = []
    for part in spec.split(","):
        m = re.fullmatch(r"([a-z])-([a-z])", part)
        if m:
            result += [c for c in LETTERS if m[1] <= c <= m[2]]
        elif part in LETTERS:
            result.append(part)
        else:
            raise ValueError(f"文字の指定が不正: {part}")
    return result


def load_prompt(name):
    """PROMPT.md の「## <name>」の節の文を返す。"""
    sections, current, fenced = {}, None, False
    with open(PROMPTS, encoding="utf-8") as f:
        for line in f:
            if line.startswith("```"):
                fenced = not fenced
            if line.startswith("## ") and not fenced:
                current = line[3:].strip()
                sections[current] = []
            elif current is not None:
                sections[current].append(line)
    if name not in sections:
        sys.exit(f"PROMPT.md に「## {name}」の節がない")
    # 本文との間を 1 行空ける
    return "".join(sections[name]).strip() + "\n\n"


class CallError(Exception):
    pass


def read_words(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as f:
        return {line.rstrip("\n") for line in f if line.strip()}
