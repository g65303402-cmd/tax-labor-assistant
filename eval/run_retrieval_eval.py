"""검색 평가: 검색 방식(dense / hybrid / hybrid_rerank)별로 정답 조문을 얼마나 위에 올리는지 측정한다.

실행: uv run python -m eval.run_retrieval_eval [질문 파일]
  - 기본 eval/retrieval_cases.jsonl: 사용자 말투 그대로의 질문
  - eval/retrieval_cases_llm.jsonl: 같은 질문을 에이전트 LLM이 search_law용으로 다시 쓴 검색어
지표
- hit@1, hit@3: 정답 조문 중 하나라도 상위 1개/3개 안에 들어온 질문 비율
- MRR: 첫 정답의 순위 역수 평균 (1위=1.0, 2위=0.5, ...)
- recall@5: 정답 조문 전체 중 상위 5개 안에 들어온 비율 (정답이 여러 개인 질문용)
"""
import json
import statistics
import sys
import time
from pathlib import Path

from app.rag.retriever import MODES, retrieve

HERE = Path(__file__).parent
K = 5


def evaluate(mode: str, cases: list[dict]) -> dict:
    rows = []
    for c in cases:
        started = time.perf_counter()
        articles = [d["article"] for d in retrieve(c["query"], top_k=K, mode=mode)]
        latency = (time.perf_counter() - started) * 1000
        found = [i for i, a in enumerate(articles) if any(a.startswith(e) for e in c["expected"])]
        covered = [e for e in c["expected"] if any(a.startswith(e) for a in articles)]
        rows.append({
            "id": c["id"],
            "first_rank": found[0] + 1 if found else None,
            "recall": len(covered) / len(c["expected"]),
            "latency_ms": latency,
            "top3": articles[:3],
        })
    return {
        "mode": mode,
        "hit@1": sum(r["first_rank"] == 1 for r in rows) / len(rows),
        "hit@3": sum(r["first_rank"] is not None and r["first_rank"] <= 3 for r in rows) / len(rows),
        "mrr": statistics.mean(1 / r["first_rank"] if r["first_rank"] else 0 for r in rows),
        f"recall@{K}": statistics.mean(r["recall"] for r in rows),
        "latency_p50_ms": statistics.median(r["latency_ms"] for r in rows),
        "rows": rows,
    }


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "retrieval_cases.jsonl"
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    results = []
    for mode in MODES:
        retrieve("워밍업", mode=mode)  # 모델 로딩 시간을 지연시간에서 빼기 위해
        results.append(evaluate(mode, cases))

    print(f"\n{path.name}: 질문 {len(cases)}개\n")
    print(f"{'방식':<15}{'hit@1':>8}{'hit@3':>8}{'MRR':>8}{'recall@5':>10}{'p50(ms)':>10}")
    for r in results:
        print(f"{r['mode']:<15}{r['hit@1']:>8.0%}{r['hit@3']:>8.0%}{r['mrr']:>8.3f}{r[f'recall@{K}']:>10.0%}{r['latency_p50_ms']:>10.0f}")

    print("\n1위가 정답이 아닌 질문:")
    for r in results:
        for row in r["rows"]:
            if row["first_rank"] != 1:
                print(f"  [{r['mode']}] {row['id']}: 정답 순위 {row['first_rank'] or '5위 밖'} | 상위3 {row['top3']}")

    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"retrieval_{path.stem}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
