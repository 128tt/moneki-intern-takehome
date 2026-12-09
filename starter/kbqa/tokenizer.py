"""分词。

中文没有空格，按空白切会得到“发票怎么开”这种整句 token，BM25 永远匹配不上。
这里改成：ASCII 按词切，中文切单字 + 相邻二元组（bigram），这是无词典中文检索的常规做法。
"""

from __future__ import annotations

import re
import unicodedata

#: 分词规则变了，索引缓存必须失效。
TOKENIZER_VERSION = "tokenizer-3"

#: 中文里几乎不携带信息的字。只用在“查询覆盖率”上，索引照常保留全部词。
STOP_CHARS = frozenset("的了吗呢是在有和与及或就都也还把被给对从向于个些这那哪什么怎样如何多少几请帮我你他它可以能要想会一下少吧啊呀们么样过得着为所")
STOP_WORDS = frozenset("the a an of to in is are and or for on at it this that how what".split())

#: ASCII 字母数字串，或一整段连续汉字。
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.\-]*|[\u3400-\u4dbf\u4e00-\u9fff]+")


def normalise(text: str) -> str:
    """全角转半角、统一大小写，比较与分词都走这一层。"""
    return unicodedata.normalize("NFKC", text or "").lower()


def tokenize(text: str) -> list[str]:
    """ASCII 按词、中文按“单字 + 二元组”切，直接喂给 BM25。"""
    tokens: list[str] = []
    for chunk in _TOKEN_RE.findall(normalise(text)):
        if chunk[0].isascii():
            tokens.append(chunk)
            continue
        if len(chunk) == 1:
            tokens.append(chunk)
            continue
        tokens.extend(chunk)
        tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return tokens


def content_tokens(text: str) -> list[str]:
    """去掉虚词之后的查询词，用来算“这个问题被文档覆盖了多少”。"""
    kept = []
    for token in tokenize(text):
        if token in STOP_WORDS:
            continue
        if len(token) == 1 and token in STOP_CHARS:
            continue
        if all(char in STOP_CHARS for char in token):
            continue
        kept.append(token)
    return kept
