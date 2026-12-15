"""QA 검수(2026-12-14)에서 찾은 법 계산 버그의 회귀 테스트. 기대값은 손으로 계산했다."""
from datetime import date

import pytest

from app.tools import payroll as p
from app.tools.contract import generate_employment_contract
from app.tools.leave import annual_leave_days
from app.tools.registry import run_tool
from app.tools.severance import one_year_end, severance_pay


# ---- 퇴직금: 1년 판정은 재직 365일이 아니라 달력 기준 (민법 제160조) ----
@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2023-03-01", "2024-02-29"),  # 윤년이 끼면 366일째에 1년이 찬다
        ("2025-01-01", "2025-12-31"),
        ("2024-02-29", "2025-02-28"),  # 다음 해에 2월 29일이 없으면 그 달 말일
        ("2025-03-15", "2026-03-14"),
    ],
)
def test_one_year_end(start, end):
    assert one_year_end(date.fromisoformat(start)) == date.fromisoformat(end)


def test_leap_year_one_day_short_is_not_eligible():
    # 이전 버그: 재직 365일이라 대상으로 판정하고 2,934,780원을 안내했다 (1년은 2024-02-29까지 근무해야 찬다)
    r = severance_pay(40, start_date="2023-03-01", last_work_date="2024-02-28", monthly_wage=3_000_000)
    assert r.service_days == 365 and not r.eligible and r.severance_pay == 0
    assert "2024-02-29" in r.explanation


def test_leap_year_full_year_is_eligible():
    r = severance_pay(40, start_date="2023-03-01", last_work_date="2024-02-29", monthly_wage=3_000_000)
    assert r.eligible and r.service_days == 366


def test_service_months_boundary():
    assert not severance_pay(40, service_months=11).eligible
    assert severance_pay(40, service_months=12).eligible


# ---- 최저임금: 주 40시간 초과분은 5인 이상에서 연장근로라 비교에서 뺀다 ----
@pytest.mark.parametrize(("weekly", "monthly"), [(40, 209), (35, 183), (20, 104), (15, 78), (48, 243)])
def test_monthly_standard_hours(weekly, monthly):
    # (주 소정근로 + 주휴) × 365 ÷ 84, 정수 반올림. 35시간은 정확히 182.5 → 183
    assert p.monthly_standard_hours(weekly) == monthly


def test_over_40_hours_five_or_more_includes_overtime_premium():
    # 월급을 연장수당 포함 총액으로 본다: 209 + 8 × 1.5 × 365/84 = 261.1 → 261시간 × 10,320원
    r = p.check_minimum_wage(2_200_000, 48, employees=6)
    assert r.monthly_hours == 261 and r.minimum_monthly == 2_693_520 and not r.compliant


def test_qa_case_50h_220man_is_not_compliant():
    # QA 반례: 주 50시간, 월 220만원 → 이전 수정은 '준수'로 안내 (실제 시급 약 8,023원)
    r = p.check_minimum_wage(2_200_000, 50, employees=10)
    assert r.monthly_hours == 274 and r.minimum_monthly == 2_827_680 and not r.compliant


def test_overtime_paid_separately_uses_40h_basis():
    r = p.check_minimum_wage(2_200_000, 48, employees=6, overtime_paid_separately=True)
    assert r.monthly_hours == 209 and r.compliant and any("따로" in n for n in r.notes)


def test_over_40_hours_four_or_less_counts_all_hours():
    # 4명 이하는 근로시간 제한이 없어 48시간 전부가 소정근로: 243시간 × 10,320원
    r = p.check_minimum_wage(2_200_000, 48, employees=4)
    assert r.counted_weekly_hours == 48 and r.minimum_monthly == 2_507_760 and not r.compliant


def test_over_40_hours_unknown_size_uses_strict_basis_and_asks():
    r = p.check_minimum_wage(2_200_000, 48)
    assert r.minimum_monthly == 2_693_520 and not r.compliant and any("근로자 수" in n for n in r.notes)


@pytest.mark.parametrize("args", [{"monthly_wage": 2_000_000, "weekly_hours": 0}, {"monthly_wage": -1}])
def test_minimum_wage_bad_input_is_error(args):
    assert "error" in run_tool("check_minimum_wage", args)


def test_contract_48h_six_employees_warns_minimum_wage():
    r = generate_employment_contract(
        employer_name="행복카페", employee_name="홍길동", start_date="2026-12-01", workplace="서울", job_description="홀",
        work_days=["월", "화", "수", "목", "금", "토"], start_time="09:00", end_time="18:00", break_minutes=60,
        wage_type="monthly", wage_amount=2_200_000, pay_day=10, employees=6,
    )
    assert any("최저" in w for w in r.warnings)  # 연장 1.5배 포함 최소 총액 2,693,520원에 미달
    assert any("연장근로" in w for w in r.warnings)


# ---- 원 단위 반올림과 음수 입력 ----
def test_half_won_rounds_up():
    assert p.overtime_pay(10_323, 1, employees=5).overtime_pay == 15_485  # 15,484.5 → 15,485 (전에는 15,484)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("weekly_holiday_pay", {"hourly_wage": -1, "weekly_hours": 20}),
        ("overtime_pay", {"hourly_wage": 10_000, "overtime_hours": -5, "employees": 5}),
        ("overtime_pay", {"hourly_wage": 10_000, "employees": -1}),
    ],
)
def test_negative_input_is_error(name, args):
    assert "error" in run_tool(name, args)


# ---- 연차: 출근율 80% 미만이면 개근한 달 수를 물어야 한다 ----
def test_under_80_percent_without_months_asks():
    err = run_tool("annual_leave_days", {"employees": 10, "service_months": 24, "weekly_hours": 40, "attended_80_percent": False})
    assert "error" in err and "개근한 달 수" in err["error"]
    assert annual_leave_days(10, 24, attended_80_percent=False, months_fully_attended=5).days == 5


# ---- 연차: 주 근로시간은 선택. 없으면 40시간 가정을 결과에 밝힌다 (필수로 두면 모델이 계산 대신 되물었다) ----
def test_leave_without_weekly_hours_assumes_full_time_and_says_so():
    r = annual_leave_days(20, 120)
    assert r.days == 19 and r.hours == 152 and any("주 40시간" in n for n in r.notes)
    assert "error" not in run_tool("annual_leave_days", {"employees": 20, "service_months": 120})
