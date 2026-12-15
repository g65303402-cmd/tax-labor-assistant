"""data/raw/*.md|*.txt 문서를 조문 단위로 잘라 Qdrant에 저장한다.

실행: uv run python -m app.rag.ingest
"""
import re
import uuid
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from app.config import settings
from app.rag.embedder import embed, get_embedder

# "제55조(휴일)", "제18조의2(...)" 같은 조문 시작 지점 또는 "## 제목"에서 자른다
ARTICLE_RE = re.compile(r"(?m)^(?=#*\s*제\d+조(?:의\d+)?\s*[\(（]|##\s)")
MAX_CHARS = 1500

# 세무 법령은 소상공인 세무 도구와 관련된 조문만 색인한다 (명세 D3).
# 전체를 넣으면 조문이 약 3배로 늘어 노무 검색 hit@1이 88% → 81%로 떨어졌다 (퇴직소득 조문이 퇴직금 질문을 가로챔).
# 목록에 없는 법령(노동법)은 전부 색인한다. 조문 목록 근거: 세무 조사 6절 (docs/specs/2026-12-16-tax-tools-and-erp.md).
ARTICLE_ALLOWLIST: dict[str, frozenset[str]] = {
    "소득세법": frozenset(
        ["제12조", "제14조", "제19조", "제20조", "제47조", "제50조", "제51조", "제51조의3", "제52조", "제55조", "제59조", "제59조의2", "제59조의4", "제65조", "제70조", "제70조의2", "제86조", "제127조", "제128조", "제129조", "제134조", "제137조", "제144조의2", "제160조", "제164조", "제164조의3"]
    ),
    "소득세법_시행령": frozenset(["제17조", "제133조", "제143조", "제145조", "제186조", "제189조", "제194조", "제208조", "제213조"]),
    "부가가치세법": frozenset(
        ["제5조", "제30조", "제37조", "제38조", "제39조", "제46조", "제48조", "제49조", "제61조", "제62조", "제63조", "제66조", "제67조", "제69조"]
    ),
    "부가가치세법_시행령": frozenset(["제109조", "제111조"]),
}
ARTICLE_NO_RE = re.compile(r"^(제\d+조(?:의\d+)?)")


def keep_chunk(chunk: dict) -> bool:
    """허용 목록이 있는 법령이면 목록의 조문만 남긴다."""
    allow = ARTICLE_ALLOWLIST.get(chunk["source"])
    if allow is None:
        return True
    m = ARTICLE_NO_RE.match(chunk["article"])
    return bool(m and m.group(1) in allow)


def chunk_document(text: str, source: str) -> list[dict]:
    parts = [p.strip() for p in ARTICLE_RE.split(text) if p.strip()]
    chunks = []
    for part in parts:
        title = part.splitlines()[0].lstrip("# ").strip()[:80]
        # 너무 긴 조문은 문단 기준으로 다시 자른다
        buf = ""
        for para in part.split("\n\n"):
            if len(buf) + len(para) > MAX_CHARS and buf:
                chunks.append({"text": buf.strip(), "source": source, "article": title})
                buf = ""
            buf += para + "\n\n"
        if buf.strip():
            chunks.append({"text": buf.strip(), "source": source, "article": title})
    return chunks


def main() -> None:
    raw = Path(settings.raw_dir)
    files = sorted([*raw.glob("*.md"), *raw.glob("*.txt")])
    files = [f for f in files if f.name.lower() != "readme.md"]
    if not files:
        raise SystemExit(f"{raw} 에 문서가 없습니다. data/raw/README.md 를 참고하세요.")

    chunks = []
    for f in files:
        chunks += [c for c in chunk_document(f.read_text(encoding="utf-8"), source=f.stem) if keep_chunk(c)]
    print(f"문서 {len(files)}개 → 청크 {len(chunks)}개")

    vectors = embed([f"{c['article']}\n{c['text']}" for c in chunks])

    client = QdrantClient(path=settings.qdrant_path)
    if client.collection_exists(settings.collection):
        client.delete_collection(settings.collection)
    client.create_collection(
        settings.collection,
        vectors_config=VectorParams(size=get_embedder().get_sentence_embedding_dimension(), distance=Distance.COSINE),
    )
    client.upsert(
        settings.collection,
        points=[PointStruct(id=str(uuid.uuid4()), vector=v, payload=c) for v, c in zip(vectors, chunks)],
    )
    print(f"저장 완료: {settings.qdrant_path} / {settings.collection}")


if __name__ == "__main__":
    main()
