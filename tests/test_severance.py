import pytest

from app.tools.registry import run_tool
from app.tools.severance import severance_pay


def test_exact_dates():
    # 2025-01-01 ~ 2026-03-31: 재직 455일, 퇴직일 4/1 기준 직전 3개월 = 1~3월 90일
    r = severance_pay(40, start_date="2025-01-01", last_work_date="2026-03-31", monthly_wage=3_000_000)
    assert r.eligible and r.service_days == 455
    assert r.average_daily_wage == 100_000
    assert r.severance_pay == 3_739_726  # 100,000 × 30 × 455 / 365
    assert r.payment_deadline == "2026-04-15"  # 퇴직일부터 14일
    assert "3,739,726원" in r.explanation


def test_under_five_employees_still_eligible():  # 모델이 "5인 미만은 퇴직금 의무 없음"이라고 틀리게 답한 사례
    r = severance_pay(25, service_months=18, monthly_wage=2_000_000, employees=3)
    assert r.eligible and r.severance_pay > 0
    assert any("5인 미만 사업장도 지급" in n for n in r.notes)


@pytest.mark.parametrize(
    ("kwargs", "word"),
    [({"weekly_hours": 40, "service_months": 11}, "1년 미만"), ({"weekly_hours": 14, "service_months": 20}, "15시간 미만")],
)
def test_not_eligible(kwargs, word):
    r = severance_pay(**kwargs)
    assert not r.eligible and r.severance_pay == 0 and word in r.reason


def test_eligibility_without_wage():
    r = severance_pay(40, service_months=14)
    assert r.eligible and r.severance_pay == 0 and "3개월 임금" in r.explanation


def test_bonus_and_month_end_dates():
    # 퇴직일 3/31 → 직전 3개월 12/31~3/30, 상여금 연 120만원의 3/12 = 30만원 포함
    r = severance_pay(40, start_date="2024-03-01", last_work_date="2026-03-30", wages_last_3_months=7_500_000, annual_bonus=1_200_000)
    assert r.service_days == 760
    assert r.average_daily_wage == (7_500_000 + 300_000) // 90


def test_general_question_returns_fixed_rules():  # LLM이 "근로기준법 제82조"라고 지어낸 사례
    r = run_tool("severance_pay", {})
    assert r["eligible"] is None and "근속 기간" in r["reason"]
    assert "제8조" in r["explanation"] and "5인 미만 사업장도 적용" in r["explanation"] and "14일" in r["explanation"]


def test_bad_dates_are_tool_error():
    assert "error" in run_tool("severance_pay", {"weekly_hours": 40, "start_date": "2026-05-01", "last_work_date": "2026-01-01"})
