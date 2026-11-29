"""BM25 키워드 검색.

형태소 분석기 없이 한국어를 다루기 위해 '어절 + 글자 bigram'으로 토큰화한다.
"퇴직금을" → ["퇴직금을", "퇴직", "직금", "금을"] 이라서 조사가 붙어도 "퇴직금"과 겹치는 토큰이 생긴다.
조문 번호("제60조")와 숫자("15시간")는 어절 그대로 남아 정확 매칭에 강하다. 이게 dense 검색이 약한 부분이다.
"""
import re

from rank_bm25 import BM25Okapi

_WORD_RE = re.compile(r"[0-9A-Za-z가-힣]+")


def tokenize(text: str) -> list[str]:
    tokens = []
    for word in _WORD_RE.findall(text.lower()):
        tokens.append(word)
        if len(word) > 2 and re.search(r"[가-힣]", word):
            tokens += [word[i : i + 2] for i in range(len(word) - 1)]
    return tokens


class BM25Index:
    def __init__(self, docs: list[dict]):
        """docs: Qdrant payload 목록 (article, text, source 포함)."""
        self.docs = docs
        self._bm25 = BM25Okapi([tokenize(f"{d['article']}\n{d['text']}") for d in docs]) if docs else None

    def search(self, query: str, limit: int) -> list[tuple[dict, float]]:
        if not self._bm25:
            return []
        scores = self._bm25.get_scores(tokenize(query))
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [(self.docs[i], float(scores[i])) for i in ranked[:limit] if scores[i] > 0]
