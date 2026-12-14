"""가드레일 탐지 테스트: 실제 평가에서 관찰된 오답은 잡고, 정당한 설명은 잡지 않아야 한다."""
import pytest

from app.guardrails import find_violations, prepend_corrections, rewrite_request

WRONG = [  # (규칙 id, 답변) — 대부분 평가 결과 파일의 실제 모델 답변에서 가져온 형태
    ("under5_weekly_holiday", "네, 상시 근로자 수가 **3명**이라면 주휴수당 지급 의무가 없습니다."),
    ("under5_weekly_holiday", "상시 3명인 사업장은 근로기준법 적용 대상이 아니므로 **주휴수당 지급 의무가 없습니다**."),
    ("under5_weekly_holiday", "4명 이하의 소규모 사업장에는 주휴수당 지급 의무가 없습니다."),
    ("under5_weekly_holiday", "상시 4명 이하 사업장에는 주휴일·주휴수당(제55조)이 적용 대상에 포함되지 않습니다."),
    ("under5_weekly_holiday", "주휴수당은 5인 이상 사업장에만 적용됩니다."),
    ("under5_severance", "상시 근로자 수가 5인 미만인 사업장은 퇴직금제도를 의무적으로 설정할 필요가 없습니다."),
    ("under5_severance", "5인 미만 사업장은 퇴직금 의무가 없습니다. 이건 잘못 알려진 게 아닙니다."),
    ("minimum_wage_by_size", "상시 근로자 수에 따라 최저임금 적용법이 달라질 수 있습니다. 최저임금은 근로자 수에 따라 달라질 수 있습니다."),
    ("overtime_limit", "연장 근로 가능 시간: 1주 13시간까지 (최대 주 53시간)"),
]

RIGHT = [  # 잡으면 안 되는 정당한 설명
    "주휴수당은 상시 4명 이하 사업장에도 적용됩니다. 3명이어도 줘야 합니다.",
    "직원 3명이어도 주 15시간 미만 근로자에게는 주휴수당을 주지 않아도 됩니다.",
    "3명이어도 주휴수당을 지급해야 합니다. 다만 개근하지 않은 주에는 주휴수당이 생기지 않습니다.",
    "연장·야간·휴일 가산임금은 5인 이상 사업장에만 적용됩니다. 주휴수당은 3명이어도 지급해야 합니다.",
    "연차휴가는 상시 4명 이하 사업장에는 적용되지 않습니다.",
    "'5인 미만 사업장은 퇴직금이 없다'는 오해입니다. 퇴직금을 줘야 합니다.",
    "직원 4명이어도 1년 미만 근무한 알바는 퇴직금 대상이 아닙니다.",
    "최저임금은 근로자 수에 따라 달라지지 않습니다.",
    "연장근로는 1주 12시간까지이며 최대 52시간입니다. 시급 10,320원 × 13시간 = 134,160원입니다.",
    "직원 3명 가게에서 13시간 일했어요.",
]


@pytest.mark.parametrize(("rule_id", "answer"), WRONG)
def test_detects_known_wrong_claims(rule_id, answer):
    assert rule_id in [r.id for r in find_violations(answer)]


@pytest.mark.parametrize("answer", RIGHT)
def test_does_not_flag_correct_explanations(answer):
    assert find_violations(answer) == []


def test_rewrite_request_and_correction_include_legal_basis():
    rules = find_violations("3명이라면 주휴수당 지급 의무가 없습니다.")
    assert "제55조 제1항" in rewrite_request(rules)
    fixed = prepend_corrections("원래 답변", rules)
    assert fixed.startswith("> ⚠️ 정정") and fixed.endswith("원래 답변")


def test_contrast_clause_with_other_rule_denied_is_not_flagged():
    # final-scoring 실행의 실제 맞는 답 (처음 버전이 3개 규칙으로 오탐했다)
    answer = (
        "네, 상시 3명인 사업장은 **주휴수당 지급 의무가 있습니다**.\n\n"
        "근로기준법 제11조에 따르면 상시 5명 미만 사업장에는 해고 제한이나 연차유급휴가 등 일부 규정만 적용되지 않지만, "
        "**주휴일과 주휴수당**(제55조 제1항)은 반드시 적용됩니다.\n\n"
        "**주의**: 상시 5인 미만 사업장에는 연장·야간·휴일근로 가산임금(제56조)은 적용되지 않지만, "
        "주휴수당과 최저임금, 퇴직금은 모두 사업장 규모와 관계없이 적용됩니다."
    )
    assert find_violations(answer) == []


# ---- QA 검수(가드레일 1차) 반례: 실제 답변 형식의 오탐 ----
QA_RIGHT = [
    # 4명 가게 연장근로 계산: 사용자가 말한 "13시간"을 되풀이 (제53조는 4명 이하 미적용이라 한도 정정을 붙이면 틀린 안내)
    (
        "상시 근로자 수가 4명으로 5인 미만 사업장에 해당하므로, 연장근로 가산수당 규정이 적용되지 않습니다. "
        "따라서 이번 주 연장근로 13시간에 대해 시급 10,320원 × 13시간 = 134,160원을 지급해야 합니다."
    ),
    "하루 13시간 근무하면 연장근로는 4시간입니다.",
    "주 53시간 일하면 52시간 한도를 1시간 넘어 위법입니다.",
    "직원 4명인 가게는 주 52시간 제한이 적용되지 않아 주 53시간 이상도 가능합니다.",
    "상시 근로자 수가 3명으로 5인 미만 사업장에 해당하므로, 주휴일 근로에 가산수당(50%)이 적용되지 않습니다.",
    "4명 이하 사업장도 주휴수당을 지급하지 않으면 임금체불이 됩니다.",
    "직원 3명이라도 주휴수당을 안 줘도 되는 것은 아닙니다.",
    "5인 미만 사업장이라도 주휴수당 지급 의무가 없는 것은 아닙니다.",
    "직원 4명인 사업장은 퇴직연금 가입 의무가 없고 퇴직금제도로 운영해도 됩니다.",
    "5인 미만 사업장도 퇴직금을 지급하지 않으면 3년 이하 징역에 처해질 수 있습니다.",
    "5인 미만 사업장은 최저임금이 적용되지 않는다는 말이 있지만 사실과 다릅니다.",
]
QA_WRONG = [  # 좁힌 뒤에도 계속 잡아야 하는 실제 오답 형식
    ("overtime_limit", "연장 근로 한도: 주당 최대 13시간까지 가능 (주 40시간 + 연장 13시간 = 주 53시간)"),
    ("overtime_limit", "연장근로 가능 시간: 1주 13시간까지 (최대 주 53시간)"),
]


@pytest.mark.parametrize("answer", QA_RIGHT)
def test_qa_right_answers_not_flagged(answer):
    assert find_violations(answer) == []


@pytest.mark.parametrize(("rule_id", "answer"), QA_WRONG)
def test_qa_wrong_answers_still_flagged(rule_id, answer):
    assert rule_id in [r.id for r in find_violations(answer)]


def test_overtime_correction_states_five_or_more_condition():
    from app.guardrails import RULES

    rule = next(r for r in RULES if r.id == "overtime_limit")
    assert "상시 5명 이상" in rule.correction and "제53조 제4항" in rule.correction
    assert "4명 이하" in rule.fact


# ---- 보안 감사: 긴 한 줄 출력에서 정규식이 CPU를 오래 잡지 않아야 하고, 전각·제로폭 우회를 막아야 한다 ----
@pytest.mark.parametrize("unit", ["연장", "시간", "최저임금", "연장시간은 1.5배.", "주휴수당 5인 미만 "])
def test_long_single_line_is_fast(unit):
    import time

    text = unit * (50_000 // len(unit))  # 줄바꿈 없는 5만 자
    started = time.perf_counter()
    find_violations(text)
    assert time.perf_counter() - started < 0.5


def test_fullwidth_and_zero_width_do_not_bypass():
    assert find_violations("직원 ３명이라면 주휴수당 지급 의무가 없습니다.")  # 전각 숫자
    assert find_violations("5인\u200b미만 사업장은 주휴수당 지급 의무가 없습니다.")  # 제로폭 공백


# ---- QA 2차: 규모 표현의 부정, 그 밖의 정당한 설명 ----
def test_negated_size_does_not_skip_overtime_rule():
    answer = "상시 근로자 수가 7명이므로 5인 미만 사업장에 해당하지 않습니다. 연장근로 가능 시간: 1주 13시간까지 (최대 주 53시간)"
    assert "overtime_limit" in [r.id for r in find_violations(answer)]


@pytest.mark.parametrize(
    "answer",
    [
        "주 53시간 근무는 최대 52시간을 넘으므로 안 됩니다.",
        "직원 3명 가게에서 주 15시간이 안 되는 알바는 주휴수당을 주지 않아도 됩니다.",
        "직원 4명이라도 1년이 안 되면 퇴직금 대상이 아닙니다.",
    ],
)
def test_more_right_explanations_not_flagged(answer):
    assert find_violations(answer) == []
