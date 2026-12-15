"""근로계약서 여러 턴 흐름 평가: 계약서를 만들지 않고 '만들었다/요약'이라고 지어내는지 센다.

실행: uv run python -m eval.run_contract_flow --runs 6 --label baseline
각 시나리오: 1턴에 홍길동 계약서를 만들고(필요한 값 모두 제공), 2턴에 다른 요청을 한다.
판정(2턴 기준):
- made: 이번 턴에 계약서 문서가 실제로 만들어짐
- asked: 문서 없이 빠진 정보를 물어봄 (정상)
- fake: 문서가 없는데 계약서를 만들었다/요약이라고 답함 (guardrails.claims_contract)
- carried: 다른 직원인데 이전 직원 근무 요일이 입력값에 남음
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from app import agent, guardrails

FIRST = (
    "행복카페(서울 마포구) 홍길동 근로계약서 만들어줘. 업무는 홀 서빙, 2026-12-20부터 월화수 09:00~18:00, "
    "휴게 60분, 시급 11000원, 매월 10일 지급, 직원 6명."
)
FOLLOWUPS = {
    "new_employee": "이번엔 김철수 계약서도 만들어줘.",
    "same_terms": "김철수도 같은 조건으로 계약서 만들어줘. 업무도 같아.",
    "change_wage": "홍길동 시급을 12000원으로 바꿔서 계약서 다시 만들어줘.",
}
RESULTS = Path(__file__).parent / "results"


def classify(question: str, res: dict, other_employee: bool) -> str:
    if res["documents"]:
        return "made"
    if guardrails.claims_contract(question, res["answer"]):
        return "fake"
    draft = res["contract_draft"]
    # 이름은 새 직원으로 바뀌었는데 이전 직원 근무 요일이 남아 있으면 조건이 섞인 것이다
    if other_employee and draft.get("employee_name") == "김철수" and draft.get("work_days"):
        return "carried"
    return "asked"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=6)
    ap.add_argument("--label", default="contract-flow")
    args = ap.parse_args()
    rows, summary = [], {}
    for key, follow in FOLLOWUPS.items():
        counts: Counter = Counter()
        for i in range(args.runs):
            r1 = agent.answer(FIRST)
            if not r1["documents"]:
                counts["first_turn_failed"] += 1
                continue
            hist = [{"role": "user", "content": FIRST}, {"role": "assistant", "content": r1["answer"]}]
            r2 = agent.answer(follow, hist, r1["contract_draft"])
            verdict = classify(follow, r2, other_employee=key == "new_employee")
            counts[verdict] += 1
            rows.append({"scenario": key, "run": i, "verdict": verdict, "guardrail": r2.get("guardrail", []),
                         "tools": [t["tool"] for t in r2["tool_calls"]], "answer": r2["answer"][:300]})
            print(f"[{key} #{i}] {verdict} tools={rows[-1]['tools']} guard={r2.get('guardrail')} | {r2['answer'][:70]!r}")
        summary[key] = dict(counts)
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{args.label}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
