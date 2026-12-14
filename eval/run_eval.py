"""에이전트 평가 (eval/cases.jsonl, 50문항).

실행: uv run python -m eval.run_eval [--label 이름] [--only id1,id2]
결과는 eval/results/<label 또는 모델명>.json 에 저장 → 모델 비교표의 원자료가 된다.

문항 필드와 채점
- expected_tool: 문자열(그 도구를 불러야 함) | 목록(그중 하나) | null(계산·계약서 도구를 부르지 말고 되물어야 함, 법령 검색은 허용)
- expected_numbers: 답변에 모두 들어 있어야 하는 값 ("215만 6,880원"·"5만 6천 8백 80원" 같은 표기도 인정)
- expected_any: 이 중 하나는 답변에 있어야 함
- forbidden: 답변에 나오면 안 되는 말 (이전에 관찰된 틀린 설명)
- expect_document: 계약서 문서가 만들어져야 하는지(true) / 아직 만들면 안 되는지(false)
통과(pass) = 위 조건을 모두 만족
"""
import argparse
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

from app import observability
from app.agent import answer
from app.config import settings
from app.tools.registry import TOOL_FUNCTIONS

HERE = Path(__file__).parent
ACTION_TOOLS = set(TOOL_FUNCTIONS)  # 계산·계약서 도구 전부 (법령 검색 search_law는 제외). 도구가 늘어도 자동 반영

# 단위(억·만·천·백)가 하나라도 붙은 금액: "215만6880", "5만6천8백80", "2천만", "1억2000만500" (공백·쉼표 제거 후)
_KOREAN_AMOUNT = re.compile(r"\d+(?:억|만|천|백)(?:\d*(?:억|만|천|백))*\d*")
_TOKEN = re.compile(r"(\d+)?(억|만|천|백)?")


def _korean_to_digits(s: str) -> str:
    total = section = 0  # section: 만 아래 자릿값(천·백·일)을 모아 두는 곳
    for m in _TOKEN.finditer(s):
        num, unit = m.groups()
        if not num and not unit:
            continue
        n = int(num) if num else (0 if unit in ("억", "만") else 1)  # "천만" → 1천 × 만
        if unit == "억":
            total += (section + n) * 10**8
            section = 0
        elif unit == "만":
            total += (section + n) * 10**4
            section = 0
        elif unit == "천":
            section += n * 1000
        elif unit == "백":
            section += n * 100
        else:
            section += n
    return str(total + section)


def normalize(text: str) -> str:
    """수치 비교용 정규화: 공백·쉼표 제거, 억/만/천/백 단위 금액은 숫자로 풀어 쓴다."""
    compact = text.replace(" ", "").replace(",", "")
    return _KOREAN_AMOUNT.sub(lambda m: _korean_to_digits(m.group(0)), compact)


def score(case: dict, res: dict) -> dict:
    tools = [t["tool"] for t in res["tool_calls"]]
    text = res["answer"] or ""
    norm = normalize(text)

    expected = case["expected_tool"]
    if expected is None:
        tool_ok = not (set(tools) & ACTION_TOOLS)
    elif isinstance(expected, list):
        tool_ok = any(t in tools for t in expected)
    else:
        tool_ok = expected in tools

    nums = case.get("expected_numbers", [])
    hits = [n for n in nums if normalize(n) in norm]
    any_words = case.get("expected_any")
    any_ok = any(normalize(w) in norm for w in any_words) if any_words else True
    forbidden = [w for w in case.get("forbidden", []) if normalize(w) in norm]
    doc_ok = True
    if "expect_document" in case:
        doc_ok = bool(res.get("documents")) == case["expect_document"]

    return {
        "id": case["id"],
        "category": case.get("category", "기타"),
        "pass": tool_ok and len(hits) == len(nums) and any_ok and doc_ok and not forbidden,
        "tool_ok": tool_ok,
        "number_recall": len(hits) / len(nums) if nums else None,
        "any_ok": any_ok,
        "doc_ok": doc_ok,
        "forbidden_hits": forbidden,
        "latency_ms": res["latency_ms"],
        "tools": tools,
        "answer": text,
    }


def summarize(rows: list[dict], label: str) -> dict:
    lat = sorted(r["latency_ms"] for r in rows)
    recalls = [r["number_recall"] for r in rows if r["number_recall"] is not None]
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r["pass"])
    return {
        "label": label,
        "model": settings.llm_model,
        "cases": len(rows),
        "pass_rate": sum(r["pass"] for r in rows) / len(rows),
        "tool_accuracy": sum(r["tool_ok"] for r in rows) / len(rows),
        "number_recall": statistics.mean(recalls) if recalls else None,
        "forbidden_cases": sum(bool(r["forbidden_hits"]) for r in rows),
        "latency_p50_ms": statistics.median(lat),
        "latency_p90_ms": lat[min(len(lat) - 1, int(len(lat) * 0.9))],
        "pass_by_category": {k: f"{sum(v)}/{len(v)}" for k, v in by_cat.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", help="결과 파일 이름 (기본: 모델명)")
    parser.add_argument("--only", help="이 문항 id만 실행 (쉼표로 구분, 결과 파일을 남기지 않음)")
    args = parser.parse_args()
    label = args.label or settings.llm_model.replace(":", "_").replace("/", "_")

    cases = [json.loads(line) for line in (HERE / "cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    rows = []
    for c in cases:
        row = score(c, answer(c["question"]))
        rows.append(row)
        recall = "-" if row["number_recall"] is None else f"{row['number_recall']:.0%}"
        flags = "".join([
            "" if row["tool_ok"] else " 도구❌", "" if row["any_ok"] else " 키워드❌",
            "" if row["doc_ok"] else " 문서❌", f" 금지어{row['forbidden_hits']}" if row["forbidden_hits"] else "",
        ])
        print(f"[{'✅' if row['pass'] else '❌'}] {c['id']:24} {row['tools']} 수치 {recall}{flags} | {row['latency_ms']}ms")

    observability.flush()
    summary = summarize(rows, label)
    print("\n요약:", json.dumps(summary, ensure_ascii=False, indent=2))
    if args.only:
        return  # 일부 문항만 돌린 결과는 비교표 원자료로 쓰지 않는다
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
