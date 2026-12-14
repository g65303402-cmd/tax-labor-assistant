import pytest

from app.tools.leave import annual_leave_days
from app.tools.registry import run_tool


@pytest.mark.parametrize(
    ("months", "days"),
    [(12, 15), (24, 15), (36, 16), (48, 16), (60, 17), (120, 19), (252, 25), (360, 25)],  # 근속연수별 표 (최대 25일)
)
def test_full_time_days_by_years(months, days):
    r = annual_leave_days(10, months)
    assert r.applies and r.days == days and r.hours == days * 8


def test_three_years_is_16_not_20():  # 6일차 평가에서 LLM이 직접 계산해 20일이라고 답한 사례
    assert annual_leave_days(6, 36).days == 16


def test_first_year_monthly_accrual_capped_at_11():
    assert annual_leave_days(8, 7).days == 7
    assert annual_leave_days(8, 11, months_fully_attended=9).days == 9
    assert annual_leave_days(8, 11).days == 11


def test_under_five_employees_not_applicable():
    r = annual_leave_days(4, 36)
    assert not r.applies and r.days == 0 and "5인 미만" in r.reason


def test_under_15_hours_not_applicable():
    r = annual_leave_days(10, 36, weekly_hours=14)
    assert not r.applies and "15시간 미만" in r.reason


def test_part_time_is_prorated_in_hours():
    r = annual_leave_days(10, 36, weekly_hours=20)  # 16일 × (20÷40) × 8시간
    assert r.days == 16 and r.hours == 64
    assert any("별표 2" in n for n in r.notes)


def test_attendance_under_80_percent_uses_months_attended():
    r = annual_leave_days(10, 24, attended_80_percent=False, months_fully_attended=8)
    assert r.days == 8 and "80% 미만" in r.reason


def test_one_year_exact_note_about_leaving_right_after():
    assert any("다음 날" in n for n in annual_leave_days(10, 12).notes)


def test_bad_input_is_tool_error():
    assert "error" in run_tool("annual_leave_days", {"service_months": -1, "employees": 5})
    assert "error" in run_tool("annual_leave_days", {"service_months": 36})  # 근로자 수 누락


def test_under_five_needs_no_service_months():  # "직원 4명인데 연차 줘야 하나요?" → 근속을 몰라도 답이 나온다
    r = annual_leave_days(4)
    assert not r.applies and r.days == 0


def test_five_or_more_without_service_months_asks_for_it():
    err = run_tool("annual_leave_days", {"employees": 6, "weekly_hours": 40})
    assert "error" in err and "근속" in err["error"]
