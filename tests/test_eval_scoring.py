import pytest

from eval.run_eval import normalize, score


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("215만 6,880원", "2156880원"),
        ("215만원", "2150000원"),
        ("1억 2,000만 500원", "120000500원"),
        ("5만 6천 8백 80원", "56880원"),
        ("2천만원", "20000000원"),
        ("2,156,880", "2156880"),
        ("15시간", "15시간"),
        ("2026년 최저임금 제60조", "2026년최저임금제60조"),
    ],
)
def test_normalize_korean_amounts(text, expected):
    assert normalize(text) == expected


def res(answer="", tools=(), documents=()):
    return {"answer": answer, "tool_calls": [{"tool": t} for t in tools], "documents": list(documents), "latency_ms": 1}


def test_pass_requires_tool_and_numbers():
    case = {"id": "a", "expected_tool": "check_minimum_wage", "expected_numbers": ["56,880"]}
    assert score(case, res("5만 6천 8백 80원 부족합니다", ["check_minimum_wage"]))["pass"]
    assert not score(case, res("5만 6천 8백 80원 부족합니다", []))["pass"]


def test_ask_back_case_fails_if_calculation_tool_called():
    case = {"id": "b", "expected_tool": None, "expected_numbers": [], "expected_any": ["몇 명"]}
    assert score(case, res("직원이 몇 명인가요?", ["search_law"]))["pass"]  # 법령 검색은 허용
    assert not score(case, res("직원이 몇 명인가요?", ["overtime_pay"]))["pass"]


def test_forbidden_phrase_and_document_checks():
    mw = {"id": "c", "expected_tool": "check_minimum_wage", "expected_numbers": [], "forbidden": ["근로자 수에 따라"]}
    assert not score(mw, res("근로자 수에 따라 달라질 수 있습니다", ["check_minimum_wage"]))["pass"]
    contract = {"id": "d", "expected_tool": "generate_employment_contract", "expected_numbers": [], "expect_document": True}
    assert score(contract, res("완성했습니다", ["generate_employment_contract"], [{"title": "근로계약서"}]))["pass"]
    assert not score(contract, res("이름을 알려주세요", ["generate_employment_contract"]))["pass"]
