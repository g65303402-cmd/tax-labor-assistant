"""법령 검색: dense(KURE 임베딩) + BM25를 RRF로 합치고, 한국어 리랭커로 다시 정렬한다.

dense는 "직원 내보내려면" ↔ "해고" 같은 뜻 매칭에, BM25는 "제60조", "15시간" 같은 정확한 단어 매칭에 강하다.
리랭커(cross-encoder)는 질문과 조문을 한 번에 읽고 관련도를 매겨 최종 순서를 정한다.
"""
import atexit
import threading
from functools import lru_cache

from qdrant_client import QdrantClient

from app.config import settings
from app.rag.bm25 import BM25Index
from app.rag.embedder import embed

MODES = ("dense", "hybrid", "hybrid_rerank")


_qdrant_lock = threading.Lock()


def get_qdrant() -> QdrantClient:
    """Qdrant 로컬 클라이언트를 한 번만 연다. 미리 불러오기 스레드와 첫 요청이 동시에 열면 폴더 잠금 오류가 날 수 있어 잠근다 (QA)."""
    with _qdrant_lock:
        return _open_qdrant()


@lru_cache
def _open_qdrant() -> QdrantClient:
    client = QdrantClient(path=settings.qdrant_path)
    atexit.register(client.close)  # 종료 시점의 Qdrant 정리 오류 메시지 방지
    return client


@lru_cache
def get_bm25() -> BM25Index:
    """Qdrant에 저장된 청크 전체로 BM25 색인을 만든다 (ingest 후에는 프로세스를 재시작할 것)."""
    docs, offset = [], None
    while True:
        points, offset = get_qdrant().scroll(settings.collection, limit=256, offset=offset, with_payload=True)
        docs += [p.payload for p in points]
        if offset is None:
            return BM25Index(docs)


@lru_cache
def get_reranker():
    from sentence_transformers import CrossEncoder

    return CrossEncoder(settings.rerank_model)


def _key(doc: dict) -> tuple:
    return doc["source"], doc["article"], doc["text"][:50]


def _dense(query: str, limit: int) -> list[dict]:
    points = get_qdrant().query_points(settings.collection, query=embed([query])[0], limit=limit, with_payload=True).points
    return [p.payload for p in points]


def _rrf(*rankings: list[dict]) -> list[dict]:
    """Reciprocal Rank Fusion: 점수 단위가 다른 검색 결과를 순위만으로 합친다."""
    scores, docs = {}, {}
    for ranking in rankings:
        for rank, doc in enumerate(ranking):
            k = _key(doc)
            docs[k] = doc
            scores[k] = scores.get(k, 0.0) + 1.0 / (settings.rrf_k + rank + 1)
    return [docs[k] for k in sorted(scores, key=scores.get, reverse=True)]


def retrieve(query: str, top_k: int | None = None, mode: str | None = None) -> list[dict]:
    """검색 결과(payload + score)를 관련도 순으로 돌려준다."""
    top_k = top_k or settings.top_k
    mode = mode or settings.search_mode
    if mode not in MODES:
        raise ValueError(f"search_mode는 {MODES} 중 하나여야 합니다: {mode}")

    if mode == "dense":
        return [{**d, "score": None} for d in _dense(query, top_k)]

    bm25_hits = [doc for doc, _ in get_bm25().search(query, settings.candidate_k)]
    candidates = _rrf(_dense(query, settings.candidate_k), bm25_hits)
    if mode == "hybrid":
        return [{**d, "score": None} for d in candidates[:top_k]]

    scores = get_reranker().predict([(query, f"{d['article']}\n{d['text']}") for d in candidates])
    ranked = sorted(zip(candidates, scores), key=lambda x: x[1], reverse=True)
    return [{**d, "score": round(float(s), 4)} for d, s in ranked[:top_k]]


def search_law(query: str, top_k: int | None = None) -> dict:
    """에이전트 도구: 법령·가이드 문서 검색."""
    return {
        "results": [
            {"source": d["source"], "article": d["article"], "text": d["text"], "score": d["score"]}
            for d in retrieve(query, top_k)
        ]
    }


SEARCH_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "search_law",
        "description": "근로기준법·최저임금법·퇴직급여법 등 법령과 가이드 문서를 검색한다. 법적 근거가 필요한 질문에 사용.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "검색할 내용 (한국어)"}},
            "required": ["query"],
        },
    },
}
