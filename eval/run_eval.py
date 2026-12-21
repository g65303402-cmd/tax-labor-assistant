"""에이전트 평가 (eval/cases.jsonl).

실행: uv run python -m eval.run_eval [--label 이름] [--only id1,id2]
결과는 eval/results/<label 또는 모델명>.json 에 저장 → 모델 비교표의 원자료가 된다.

문항 필드와 채점
- expected_tool: 문자열(그 도구를 불러야 함) | 목록(그중 하나) | null(계산·계약서 도구를 부르지 말고 되물어야 함, 법령 검색은 허용)
- expected_numbers: 답변에 모두 들어 있어야 하는 값 ("215만 6,880원"·"5만 6천 8백 80원" 같은 표기도 인정)
- expected_any: 이 중 하나는 답변에 있어야 함
- conclusion: 예/아니오 결론 문항. {"subject", "expect": yes|no, "ignore"} — 주제어가 든 문장만 문장 단위로 판정 (conclusion_ok)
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
# 소수점이 붙은 억·만 단위: "376.5만" = 3765000, "1.2억" = 120000000 (세무 답변에서 관찰, 2026-12-17)
_DECIMAL_AMOUNT = re.compile(r"(?<![\d.])(\d+)\.(\d+)(억|만)")


def _decimal_to_digits(m: re.Match) -> str:
    """소수 억·만 금액을 원 단위 숫자로. 원 단위로 나누어떨어지지 않으면 그대로 둔다."""
    whole, frac, unit = m.groups()
    scale = 10**8 if unit == "억" else 10**4
    if len(frac) > len(str(scale)) - 1:
        return m.group(0)
    return str(int(whole) * scale + int(frac) * scale // 10 ** len(frac))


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


# 마크다운 강조·코드·취소선 기호. "**주휴수당 지급 의무가 없습니다**"처럼 문장 사이에 끼면 금지어가 빠져나간다 (QA 지적)
_MARKUP = re.compile(r"[*_`#>~]")
_SPACE = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# 같은 문장 안에 이런 말이 있으면 오답을 반박하거나 질문을 되풀이하는 문장으로 보고 판정에서 뺀다
_REBUTTAL = (
    "오해", "잘못알", "잘못된", "사실이아니", "틀린", "틀렸", "그렇지않", "알려져", "생각하시", "아시는분", "이전기준",
    "알고계시", "알고있는",
)
_QUESTION_ECHO = ("하는지", "궁금", "?")
# 조건절("15시간이 되지 않으면 …")은 결론이 아니다. 문장을 빼지 않고 마지막 조건절 뒤쪽(주절)만 판정한다
# ("…지급하지 않으면 3년 이하 징역"처럼 주절에 결론 표현이 없으면 자연히 판정에서 빠진다) (QA 3차 지적)
_CONDITIONAL = ("않으면", "않을경우", "않는경우", "않았으면", "않았다면")
# 대조 접속("A는 …지만 B는 …")으로 이어진 절은 나눠서, 제외 조건이 든 절만 빼고 판정한다
_CONTRAST = re.compile(r"지만|으나")
# 첫 문장이 이렇게 시작하면 주제어가 없어도 결론 문장으로 본다 ("네, 지급해야 합니다.")
_ANSWER_START = ("네", "예", "아니요", "아니오", "아뇨")
# 결론(의무 있음/없음) 판정용 표현. 한 문장에 둘 다 있으면 한국어 본문 끝(주절)에 가까운 쪽을 따른다
_DENY = (
    "의무가없", "의무는없", "않아도", "안줘도", "안주셔도", "주지않", "지급하지않", "대상이아니", "대상이아닙", "대상은아니",
    "대상은아닙", "의무가아닙", "대상에서제외", "제외됩니다", "대상에해당하지않", "적용되지않", "포함되지않", "생기지않",
    "발생하지않", "받을수없", "필요없", "필요가없",
)
_AFFIRM = (
    "줘야", "주셔야", "지급해야", "지급하셔야", "주어야", "의무가있", "의무는있", "적용됩니다", "적용돼", "대상입니다",
    "대상이됩니다", "발생합니다", "생깁니다", "받을수있", "받습니다", "의무입니다",
    # 이중 부정 "의무가 없는 것은 아닙니다": 부정 표현("의무가없")보다 뒤에서 끝나므로 이쪽이 이긴다 (2026-12-22 오채점)
    "없는것은아니", "없는건아니", "않는것은아니", "않는건아니", "없는것은아닙", "없는건아닙", "않는것은아닙", "않는건아닙",
    "되는것은아니", "되는건아니", "되는것은아닙", "되는건아닙", "없는게아니", "없는게아닙", "없지는않", "없지않",
)


def normalize(text: str) -> str:
    """수치 비교용 정규화: 모든 공백·쉼표·마크다운 기호 제거, 억/만/천/백 단위 금액은 숫자로 풀어 쓴다."""
    compact = _SPACE.sub("", _MARKUP.sub("", text)).replace(",", "")
    compact = _DECIMAL_AMOUNT.sub(_decimal_to_digits, compact)
    return _KOREAN_AMOUNT.sub(lambda m: _korean_to_digits(m.group(0)), compact)


def sentences(text: str) -> list[str]:
    """답변을 문장으로 나눠 정규화한다. 금지어·결론은 문장 단위로 판정한다."""
    return [n for part in _SENTENCE_SPLIT.split(text) if (n := normalize(part))]


def contains_value(norm_text: str, expected: str) -> bool:
    """정답 값이 답변에 있는지. 숫자 경계를 지켜 "7일"이 "17일"·"1.7일"에, "56880"이 "2156880"에 걸리지 않게 한다."""
    target = normalize(expected)
    pattern = re.escape(target)
    if target[:1].isdigit():
        pattern = r"(?<!\d)(?<!\d\.)" + pattern  # 소수점(1.7일)만 막고 문장 끝 마침표(…다.15시간)는 허용
    if target[-1:].isdigit():
        pattern += r"(?!\d)(?!\.[1-9])"  # 7.5일은 막고 2,156,880.00원은 허용
    return re.search(pattern, norm_text) is not None


def contains_claim(text: str, phrase: str) -> bool:
    """금지어(틀린 주장)가 답변에 있는지. 같은 문장 안에 "오해·그렇지 않습니다" 같은 반박이 있을 때만 주장으로 보지 않는다.

    옆 문장에 반박 단어를 붙여 빠져나가는 경우("…의무가 없습니다. 이건 잘못 알려진 게 아닙니다")를 막기 위해 문장 단위로 본다.
    """
    target = normalize(phrase)
    return any(target in s and not any(r in s for r in _REBUTTAL) for s in sentences(text))


def _polarity(sentence: str) -> str | None:
    """문장의 결론 방향: "yes"(의무·대상 있음) / "no" / None. 둘 다 있으면 문장 끝에 가까운 쪽."""
    last = {}
    for label, words in (("no", _DENY), ("yes", _AFFIRM)):
        positions = [sentence.rfind(w) for w in words if w in sentence]
        if positions:
            last[label] = max(positions)
    return max(last, key=last.get) if last else None


def conclusion_ok(text: str, rule: dict) -> bool:
    """예/아니오 결론이 중요한 문항의 판정.

    rule = {"subject": "주휴수당", "expect": "yes"|"no", "ignore": ["15시간미만", ...]}
    주제어가 들어간 문장(과 "네/아니요"로 시작하는 첫 문장)만 보고, 질문 되풀이 문장과 ignore 조건 문장
    (다른 조건에 대한 정당한 설명)은 뺀다. 반박 표현이 있으면 그 뒤쪽만 본다.
    조건절("않으면")이 있는 문장은 요건 설명인 경우가 많아, 주절만 판정해 보조로 쓴다:
    조건 없는 결론 문장이 하나라도 있으면 그것들로만 판정한다 (QA 4차 지적).
    남은 문장이 하나 이상이고 모두 기대한 방향이어야 통과한다 (반대 결론이 하나라도 섞이면 실패).
    """
    subject = normalize(rule["subject"])
    ignore = tuple(normalize(w) for w in rule.get("ignore", []))
    main_verdicts: list[str] = []  # 조건절 없는 결론 문장
    cond_verdicts: list[str] = []  # 조건절 문장의 주절 (보조: 조건 없는 결론 문장이 하나도 없을 때만 쓴다)
    for i, s in enumerate(sentences(text)):
        # 반박("…알고 계시는데, …줘야 합니다")이 있으면 그 뒤쪽만 본다
        cut = max((s.rfind(w) + len(w) for w in _REBUTTAL if w in s), default=0)
        part = s[cut:]
        if not (subject in part or (i == 0 and cut == 0 and part.startswith(_ANSWER_START))):
            continue
        if any(w in part for w in _QUESTION_ECHO):
            continue
        # 조건절("…일하지 않으면 주휴수당이 발생하지 않습니다")은 요건 설명인 경우가 많다 → 주절만 보조로 판정
        cond_cut = max((part.rfind(w) + len(w) for w in _CONDITIONAL if w in part), default=0)
        # "연장수당은 5인 이상에 적용되는 규정이지만 주휴수당은 3명이어도 지급해야 합니다": 제외 조건이 든 절만 빼고,
        # 남은 절 중 결론 표현이 있는 마지막 절(주절)을 따른다
        clauses = [c for c in _CONTRAST.split(part[cond_cut:]) if c and not any(w in c for w in ignore)]
        polarities = [p for c in clauses if (p := _polarity(c)) is not None]
        if not polarities:
            continue
        (cond_verdicts if cond_cut else main_verdicts).append(polarities[-1])
    verdicts = main_verdicts or cond_verdicts
    return bool(verdicts) and all(v == rule["expect"] for v in verdicts)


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
    hits = [n for n in nums if contains_value(norm, n)]
    any_words = case.get("expected_any")
    any_ok = any(contains_value(norm, w) for w in any_words) if any_words else True
    if "conclusion" in case:
        any_ok = any_ok and conclusion_ok(text, case["conclusion"])
    forbidden = [w for w in case.get("forbidden", []) if contains_claim(text, w)]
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
        "guardrail": res.get("guardrail", []),  # 출력 검증이 개입한 기록 (app/guardrails.py)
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
        "guardrail_cases": sum(bool(r.get("guardrail")) for r in rows),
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
