from app.rag import retriever
from app.rag.bm25 import BM25Index, tokenize


def test_tokenize_keeps_word_and_adds_bigrams():
    tokens = tokenize("퇴직금을 제60조 15시간")
    assert "퇴직금을" in tokens and "퇴직" in tokens  # 조사가 붙어도 '퇴직' bigram이 남는다
    assert "제60조" in tokens and "15시간" in tokens  # 조문 번호·숫자는 어절 그대로


def test_bm25_finds_exact_article_number():
    docs = [
        {"source": "s", "article": "제55조(휴일)", "text": "주휴일을 보장해야 한다."},
        {"source": "s", "article": "제60조(연차 유급휴가)", "text": "15일의 유급휴가를 준다."},
        {"source": "s", "article": "제54조(휴게)", "text": "휴게시간을 주어야 한다."},
    ]  # 문서가 2개면 BM25 IDF가 0이 되므로 3개 이상 둔다
    hits = BM25Index(docs).search("제60조 연차", limit=2)
    assert hits[0][0]["article"].startswith("제60조")


def test_bm25_empty_index_returns_nothing():
    assert BM25Index([]).search("연차", limit=5) == []


def test_rrf_rewards_documents_ranked_high_in_both_lists():
    a, b, c = ({"source": "s", "article": x, "text": x} for x in "abc")
    fused = retriever._rrf([a, b, c], [b, c, a])
    assert fused[0] is b  # 양쪽에서 모두 상위권인 b가 1위
    assert len(fused) == 3  # 중복은 하나로 합친다
