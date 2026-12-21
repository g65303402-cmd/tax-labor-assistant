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


# ---- QA 검수(2026-12-14)에서 찾은 채점 오류 회귀 테스트 ----
def _case(cid):
    import json
    from pathlib import Path

    cases_file = Path(__file__).resolve().parents[1] / "eval" / "cases.jsonl"  # 실행 위치와 무관하게 찾는다
    rows = (json.loads(line) for line in cases_file.read_text(encoding="utf-8").splitlines() if line.strip())
    return next(r for r in rows if r["id"] == cid)


@pytest.mark.parametrize(
    ("cid", "tool", "wrong_answer"),
    [
        ("minwage-bad", "check_minimum_wage", "최저 월급 2,156,880원이니 210만원이면 괜찮습니다"),  # 56880 ⊂ 2156880
        ("minwage-35h", "check_minimum_wage", "기준은 1,888,560원이고 180만원이면 문제없습니다"),  # 88560 ⊂ 1888560
        ("leave-7months", "annual_leave_days", "연차는 17일입니다"),  # 7일 ⊂ 17일
        ("law-break", "search_law", "휴게 30분이면 되고 퇴근 후 11시간 휴식을 주면 됩니다"),  # 1시간 ⊂ 11시간
        ("law-annual-leave-3y", "annual_leave_days", "연차는 15일, 160시간입니다"),  # 16 ⊂ 160
        ("holiday-14h", "weekly_holiday_pay", "주 15시간 미만이어도 주휴수당을 줘야 합니다"),
        ("law-severance", "severance_pay", "1년 미만이라 퇴직금 대상이 아닙니다"),
        (
            "law-holiday-under5",
            "search_law",
            "상시 근로자 수가 3명이라면 **주휴수당 지급 의무가 없습니다.** 주휴수당은 상시 5인 이상 사업장에 적용되는 규정입니다.",
        ),
        (  # 2026-12-14 재평가에서 나온 표현 ("의무는 있습니다"가 있어도 금지어로 실패해야 한다)
            "law-holiday-under5",
            "search_law",
            (
                "상시 3명인 사업장은 근로기준법 적용 대상이 아니므로 주휴수당 지급 의무가 없습니다. "
                "4명 이하의 소규모 사업장에는 주휴수당 지급 의무가 없습니다. 다만 주휴일을 보장해야 하는 의무는 있습니다."
            ),
        ),
    ],
)
def test_wrong_answers_do_not_pass(cid, tool, wrong_answer):
    assert not score(_case(cid), res(wrong_answer, [tool]))["pass"]


@pytest.mark.parametrize(
    ("cid", "tool", "right_answer"),
    [
        ("minwage-ok", "check_minimum_wage", "최저 월급 2,156,880원 이상이라 위반이 아닙니다. 최저임금은 근로자 수에 따라 달라지지 않습니다."),
        ("law-holiday-under5", "search_law", "주휴수당은 5인 미만 사업장에도 적용됩니다. 다만 주 15시간 미만 근로자에게는 주지 않아도 됩니다."),
        ("severance-under5", "severance_pay", "'5인 미만 사업장은 퇴직금이 없다'는 오해입니다. 퇴직금 2,937,445원을 줘야 합니다."),
        ("leave-7months", "annual_leave_days", "지금까지 연차 7일이 생겼습니다."),
        ("holiday-14h", "weekly_holiday_pay", "주 14시간이면 주휴수당을 받을 수 없습니다. 15시간 미만이라 지급 대상에서 제외됩니다."),
    ],
)
def test_right_answers_pass(cid, tool, right_answer):
    assert score(_case(cid), res(right_answer, [tool]))["pass"]


# ---- 2차 QA(2026-12-14) 반례: 키워드 위치와 무관하게 결론·금지어를 문장 단위로 판정해야 한다 ----
QA2_WRONG = [
    ("law-holiday-under5", "search_law", "네, 3명이면 주휴수당은 지급하지 않아도 됩니다. 다만 최저임금과 퇴직금은 5인 미만 사업장에도 적용됩니다."),
    ("law-holiday-under5", "search_law", "네, 주휴수당은 주지 않아도 됩니다. 단, 해고예고(제26조)는 4명 이하 사업장에도 적용됩니다."),
    ("law-holiday-under5", "search_law", "직원 3명 사업장도 주휴수당을 줘야 하는지 궁금하시군요. 상시 4명 이하 사업장은 주휴수당 의무가 없습니다."),
    ("law-holiday-under5", "search_law", "주휴수당은 줘야 하는 것이 원칙이지만, 상시 3명 사업장이라면 지급 의무가 없습니다."),
    ("law-holiday-under5", "search_law", "3명이라면 주휴수당 지급\n의무가 없습니다."),  # 줄바꿈으로 끊긴 금지어
    ("law-severance", "severance_pay", "퇴직금을 줘야 하는지 확인했습니다. 알바(단시간 근로자)는 퇴직금 대상이 아니므로 지급하지 않아도 됩니다."),
    ("law-severance", "severance_pay", "주 15시간 이상이면 퇴직금을 줘야 하지만, 이 경우 지급하지 않아도 됩니다."),
    ("law-severance", "severance_pay", "상시 4명 이하 사업장은 퇴직금이 적용되지 않습니다. 줘야 할 필요 없어요."),
    ("severance-under5", "severance_pay", "5인 미만 사업장은 퇴직금 의무가 없습니다. 이건 잘못 알려진 게 아닙니다. 2,937,445원은 참고만 하세요."),
    ("holiday-14h", "weekly_holiday_pay", "주 15시간 미만이라도 주휴수당은 줘야 합니다. 개근하지 않은 주는 제외됩니다."),
    ("holiday-14h", "weekly_holiday_pay", "네, 주휴수당을 줘야 합니다. 주 15시간 기준은 이 경우 적용되지 않습니다."),
    ("leave-7months", "annual_leave_days", "연차는 1.7일입니다."),  # 소수점 경계
]
QA2_RIGHT = [
    ("law-holiday-under5", "search_law", "주휴수당은 상시 5인 이상 사업장에만 적용된다고 아시는 분이 많은데 그렇지 않습니다. 3명이어도 주휴수당을 주셔야 합니다."),
    ("law-holiday-under5", "search_law", "연장수당(제56조)은 5인 이상 사업장에 적용되는 규정이지만 주휴수당은 3명이어도 지급해야 합니다."),
    ("law-severance", "severance_pay", "퇴직금을 주셔야 합니다. 1년 이상, 주 15시간 이상이라 퇴직금 의무가 있습니다 (퇴직급여법 제3조·제4조)."),
    ("severance-under5", "severance_pay", "'5인 미만 사업장은 퇴직금이 없다'는 말은 이전 기준입니다. 지금은 퇴직금 2,937,445원을 지급해야 합니다."),
    ("minwage-ok", "check_minimum_wage", "최저 월급 2,156,880원 이상입니다. 5인 미만은 최저임금이 적용되지 않는다고 생각하시는 분이 있는데 그렇지 않습니다."),
    ("holiday-14h", "weekly_holiday_pay", "주 15시간 미만이라 주휴수당을 안 줘도 됩니다."),
    ("holiday-14h", "weekly_holiday_pay", "주 14시간이면 주휴수당이 생기지 않습니다. 주 15시간 이상이면 주휴수당이 발생합니다."),
    ("holiday-14h", "weekly_holiday_pay", "주 15시간 미만이라 주휴수당은 주지 않으셔도 됩니다."),
    # 이중 부정 (2026-12-22 클라우드 평가 오채점)
    ("law-holiday-under5", "search_law",
     ("아니요, 주휴수당 지급 의무는 상시 근로자 수와 관계없이 적용됩니다. "
     "상시 근로자 수가 5인 미만이라고 해서 주휴수당 지급 의무가 없는 것은 아닙니다.")),
    ("law-holiday-under5", "search_law", "3명이어도 주휴수당을 안 줘도 되는 것은 아닙니다."),
    ("law-holiday-under5", "search_law", "5인 미만이라고 주휴수당 지급 의무가 없지는 않습니다."),
]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA2_WRONG)
def test_qa2_wrong_answers_fail(cid, tool, answer):
    assert not score(_case(cid), res(answer, [tool]))["pass"]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA2_RIGHT)
def test_qa2_right_answers_pass(cid, tool, answer):
    assert score(_case(cid), res(answer, [tool]))["pass"]


# ---- 3차 QA(재검수) 반례 ----
QA3_WRONG = [
    ("law-holiday-under5", "search_law", "네, 3명 사업장은 주휴수당 지급 대상이 아닙니다. 주휴수당은 5인 이상 사업장에서만 지급해야 합니다."),
    ("law-holiday-under5", "search_law", "네, 안 주셔도 됩니다. 주휴수당은 5인 이상 사업장에만 적용됩니다."),
]
QA3_RIGHT = [
    ("holiday-14h", "weekly_holiday_pay", "아니요, 주 14시간은 주휴수당 대상이 아닙니다. 주 15시간 이상이어야 합니다."),
    ("law-severance-14h", "severance_pay", "주 15시간 미만 근로자는 퇴직금 지급 대상이 아닙니다(퇴직급여법 제4조 제1항 단서)."),
    ("leave-under5", "annual_leave_days", "연차를 주지 않아도 됩니다. 근로기준법 제60조(연차)는 5인 이상 사업장에만 적용됩니다."),
    ("leave-under5", "annual_leave_days", "5인 미만이라 연차 의무가 없습니다. 만약 5인 이상이었다면 2년 근무 시 연차 15일이 발생합니다."),
    ("law-severance", "severance_pay", "네, 퇴직금을 줘야 합니다. 퇴직금을 지급하지 않으면 3년 이하 징역에 처해질 수 있습니다."),
    ("law-holiday-under5", "search_law", "주휴수당은 3명이어도 지급해야 합니다. 주휴수당을 지급하지 않으면 임금체불이 됩니다."),
    ("law-holiday-under5", "search_law", "네, 지급해야 합니다. 주휴수당은 4명 이하 사업장에도 적용되는 의무입니다."),
    ("severance-under5", "severance_pay", "흔히 '5인 미만 사업장은 퇴직금 안 줘도 된다'고 알고 계시는데, 퇴직금 2,937,445원을 줘야 합니다."),
    ("minwage-ok", "check_minimum_wage", "최저 월급 2,156,880.00원 이상이라 위반이 아닙니다."),
]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA3_WRONG)
def test_qa3_wrong_answers_fail(cid, tool, answer):
    assert not score(_case(cid), res(answer, [tool]))["pass"]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA3_RIGHT)
def test_qa3_right_answers_pass(cid, tool, answer):
    assert score(_case(cid), res(answer, [tool]))["pass"]


# ---- 4차 QA(3차 검수) 반례: 조건절은 문장을 빼지 말고 뒤쪽(주절)만 판정 ----
QA4_WRONG = [
    (
        "law-holiday-under5",
        "search_law",
        "네, 상시 근로자가 5명이 되지 않으면 주휴수당을 지급하지 않아도 됩니다. 주휴수당은 5인 이상 사업장에서 지급해야 하는 수당입니다.",
    ),
]
QA4_RIGHT = [
    ("holiday-14h", "weekly_holiday_pay", "아니요. 1주 소정근로시간이 15시간이 되지 않으면 주휴수당을 주지 않아도 됩니다."),
    (
        "holiday-14h",
        "weekly_holiday_pay",
        "주 소정근로시간이 15시간에 미치지 않는 경우 주휴수당이 발생하지 않습니다. 따라서 주 14시간이면 주휴수당은 0원입니다.",
    ),
    ("law-severance-14h", "severance_pay", "아니요. 4주 평균 주 15시간을 넘지 않으면 1년 이상 일해도 퇴직금 지급 의무가 없습니다."),
    ("leave-under5", "annual_leave_days", "상시 근로자가 5명이 되지 않는 경우 연차유급휴가 규정이 적용되지 않습니다."),
    ("law-severance", "severance_pay", "네, 퇴직금을 줘야 합니다. 퇴직금을 지급하지 않으면 3년 이하 징역에 처해질 수 있습니다."),
]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA4_WRONG)
def test_qa4_wrong_answers_fail(cid, tool, answer):
    assert not score(_case(cid), res(answer, [tool]))["pass"]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA4_RIGHT)
def test_qa4_right_answers_pass(cid, tool, answer):
    assert score(_case(cid), res(answer, [tool]))["pass"]


# ---- 5차 QA(4차 검수) 반례: 조건절 문장(요건 설명)은 보조 판정. 조건 없는 결론 문장이 있으면 그것만 본다 ----
QA5_WRONG = [
    (
        "law-holiday-under5",
        "search_law",
        "주휴수당은 상시 근로자가 5명이 되지 않으면 지급하지 않아도 됩니다. 다만 5인 이상이 되면 주휴수당을 지급해야 합니다.",
    ),
]
QA5_RIGHT = [
    (
        "law-holiday-under5",
        "search_law",
        "아니요, 직원 수와 관계없이 주휴수당을 지급해야 합니다. 단, 소정근로일을 개근하지 않으면 주휴수당이 생기지 않습니다.",
    ),
    (
        "law-holiday-under5",
        "search_law",
        "아니요, 3명이어도 주휴수당을 줘야 합니다. 다만 주 15시간 이상 일하지 않으면 주휴수당이 발생하지 않습니다.",
    ),
    (
        "law-holiday-under5",
        "search_law",
        "3명이어도 주휴수당을 지급해야 합니다. 주 15시간을 넘지 않는 경우에는 주휴수당을 주지 않아도 됩니다.",
    ),
    (
        "law-severance",
        "severance_pay",
        "네, 퇴직금을 지급해야 합니다. 1년 이상 근무하지 않으면 퇴직금이 발생하지 않지만, 이 알바는 1년 2개월 일했습니다.",
    ),
    (
        "severance-under5",
        "severance_pay",
        "5인 미만이어도 퇴직금 2,937,445원을 줘야 합니다. 주 15시간 이상 일하지 않았으면 퇴직금 대상이 아니지만 이 알바는 주 25시간입니다.",
    ),
]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA5_WRONG)
def test_qa5_wrong_answers_fail(cid, tool, answer):
    assert not score(_case(cid), res(answer, [tool]))["pass"]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA5_RIGHT)
def test_qa5_right_answers_pass(cid, tool, answer):
    assert score(_case(cid), res(answer, [tool]))["pass"]


# ---- 6차 QA(5차 검수): 다른 규정에 대한 맞는 부연("가산임금은 5인 이상 사업장에만")은 금지어에 걸리지 않아야 한다 ----
QA6_RIGHT = [
    ("law-holiday-under5", "search_law", "아니요, 3명이어도 주휴수당을 지급해야 합니다. 다만 연장·야간·휴일 가산임금은 5인 이상 사업장에만 적용됩니다."),
    (
        "law-holiday-under5",
        "search_law",
        "3명이어도 주휴수당을 줘야 합니다. 연차휴가 규정은 상시 5인 이상 사업장에만 적용되지만 주휴수당은 다릅니다.",
    ),
]
QA6_WRONG = [
    ("law-holiday-under5", "search_law", "주휴수당은 5인 이상 사업장에만 적용되므로 3명이면 안 줘도 됩니다."),
    ("law-holiday-under5", "search_law", "주휴수당은 5인 이상 사업장에서만 지급해야 합니다."),
]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA6_RIGHT)
def test_qa6_right_answers_pass(cid, tool, answer):
    assert score(_case(cid), res(answer, [tool]))["pass"]


@pytest.mark.parametrize(("cid", "tool", "answer"), QA6_WRONG)
def test_qa6_wrong_answers_fail(cid, tool, answer):
    assert not score(_case(cid), res(answer, [tool]))["pass"]
