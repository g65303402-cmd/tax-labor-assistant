from app.tools import payroll as p
from app.tools.registry import run_tool


def test_monthly_standard_hours_40h_is_209():
    assert p.monthly_standard_hours(40) == 209


def test_minimum_monthly_wage_2026():
    r = p.check_minimum_wage(2_156_880)
    assert r.minimum_monthly == 2_156_880
    assert r.compliant


def test_minimum_wage_violation():
    r = p.check_minimum_wage(2_100_000)
    assert not r.compliant
    assert r.shortfall_monthly == 56_880


def test_weekly_holiday_pay_full_time():
    r = p.weekly_holiday_pay(10_320, 40)
    assert r.eligible and r.holiday_hours == 8
    assert r.weekly_holiday_pay == 82_560


def test_weekly_holiday_pay_part_time_20h():
    r = p.weekly_holiday_pay(10_320, 20)
    assert r.holiday_hours == 4
    assert r.weekly_holiday_pay == 41_280


def test_weekly_holiday_pay_under_15h():
    r = p.weekly_holiday_pay(10_320, 14)
    assert not r.eligible and r.weekly_holiday_pay == 0


def test_weekly_holiday_pay_absent():
    assert not p.weekly_holiday_pay(10_320, 40, attended_all_days=False).eligible


def test_social_insurance_3m():
    r = p.social_insurance(3_000_000)
    assert r.employee.pension == 142_500      # 4.75%
    assert r.employee.health == 107_850       # 3.595%
    assert r.employee.long_term_care == 14_170  # 107,850 × 0.9448/7.19 = 14,172 → 10원 절사
    assert r.employee.employment == 27_000    # 0.9%
    assert r.employer.employment == 34_500    # 0.9% + 0.25%


def test_social_insurance_no_float_error():
    # 회귀 테스트: float 계산 시 3,000,000 × 0.009 = 26,999.99… → 26,990원으로 잘못 절사됐었음
    for wage in (1_000_000, 2_000_000, 3_000_000, 5_000_000):
        assert p.social_insurance(wage).employee.employment == wage * 9 // 1000


def test_social_insurance_excludes_nontaxable_meal():
    r = p.social_insurance(3_200_000, nontaxable=200_000)
    assert r.taxable_base == 3_000_000


def test_overtime_under_5_employees_has_no_premium():
    r = p.overtime_pay(10_320, overtime_hours=10, employees=4)
    assert not r.applies_premium
    assert r.overtime_pay == 103_200


def test_overtime_5_plus_employees():
    r = p.overtime_pay(10_000, overtime_hours=2, night_hours=2, holiday_hours=10, employees=5)
    assert r.overtime_pay == 30_000
    assert r.night_pay == 10_000
    assert r.holiday_pay == 8 * 15_000 + 2 * 20_000


def test_run_tool_handles_bad_args():
    assert "error" in run_tool("weekly_holiday_pay", {"wrong": 1})
    assert "error" in run_tool("nope", {})


def test_weekly_holiday_pay_absent_still_reports_pay_if_attended():
    r = p.weekly_holiday_pay(10_320, 15, attended_all_days=False)
    assert not r.eligible and r.weekly_holiday_pay == 0
    assert r.pay_if_attended_all_days == 30_960  # 3시간분. LLM이 "개근했다면 × 8시간"으로 지어내지 않게


def test_weekly_holiday_explanation_names_juhyu_hours_not_break_time():
    r = p.weekly_holiday_pay(10_320, 20)
    assert "주휴시간 = 주 20시간 ÷ 40 × 8시간 = 4시간" in r.explanation
    assert "41,280원" in r.explanation and "휴게" not in r.explanation  # '휴게시간'으로 잘못 설명한 사례
    assert "15시간 미만" in p.weekly_holiday_pay(10_320, 14).explanation


# --- 시급으로 최저임금 확인 (2026-12-21 공개 데모 오답: LLM이 주휴시간을 빼고 월급을 환산해 '부족'으로 답함) ---


def test_minimum_wage_hourly_equal_is_compliant_with_holiday_hours():
    r = p.check_minimum_wage(hourly_wage=10_320, weekly_hours=40)
    assert r.compliant
    assert r.shortfall_monthly == 0
    assert r.monthly_hours == 209  # 주휴시간 포함
    assert r.monthly_wage == 2_156_880
    assert "주휴시간 포함" in r.notes[0]


def test_minimum_wage_hourly_below_minimum():
    r = p.check_minimum_wage(hourly_wage=10_000, weekly_hours=40)
    assert not r.compliant
    assert r.shortfall_monthly == (10_320 - 10_000) * 209


def test_minimum_wage_hourly_takes_precedence_over_wrong_monthly():
    # LLM이 주휴를 뺀 월급(1,787,616원)을 함께 넣어도 시급으로 판단한다
    r = p.check_minimum_wage(1_787_616, 40, hourly_wage=10_320)
    assert r.compliant
    assert r.monthly_wage == 2_156_880


def test_minimum_wage_hourly_short_week_has_no_holiday_hours():
    r = p.check_minimum_wage(hourly_wage=10_320, weekly_hours=10)
    assert r.compliant
    assert "주휴시간 포함" not in r.notes[0]


def test_minimum_wage_hourly_over_40_counts_only_40_and_notes_overtime():
    r = p.check_minimum_wage(hourly_wage=10_320, weekly_hours=48)
    assert r.compliant
    assert r.counted_weekly_hours == 40
    assert r.monthly_hours == 209
    assert "1.5배" in r.notes[1]
    small = p.check_minimum_wage(hourly_wage=10_320, weekly_hours=48, employees=3)
    assert "가산 없이" in small.notes[1]


def test_minimum_wage_needs_monthly_or_hourly():
    import pytest

    with pytest.raises(ValueError):
        p.check_minimum_wage()
    with pytest.raises(ValueError):
        p.check_minimum_wage(hourly_wage=-1)


def test_minimum_wage_tool_accepts_hourly_via_registry():
    from app.tools.registry import run_tool

    r = run_tool("check_minimum_wage", {"hourly_wage": 10_320, "weekly_hours": 40})
    assert r["compliant"] is True
    assert "error" in run_tool("check_minimum_wage", {"weekly_hours": 40})


def test_minimum_wage_hourly_rejects_bool_inf_and_huge():
    from app.tools.registry import run_tool

    for bad in (True, float("inf"), 1e28, 1_000_001):
        assert "error" in run_tool("check_minimum_wage", {"hourly_wage": bad, "weekly_hours": 40}), bad


def test_minimum_wage_hourly_fraction_below_minimum_not_hidden():
    r = p.check_minimum_wage(hourly_wage=10_319.9, weekly_hours=40)
    assert not r.compliant
    assert r.shortfall_monthly >= 1
    assert "시급 10,319원" in r.notes[0]


def test_minimum_wage_without_wage_returns_reference_values():
    # 임금 없이 불리면 오류 문구에 올해 기준값을 실어 LLM이 최저시급을 지어내지 않게 한다
    from app.tools.registry import run_tool

    err = run_tool("check_minimum_wage", {})["error"]
    assert "10,320원" in err and "2,156,880원" in err and "209시간" in err


def test_minimum_wage_reference_wording_for_short_and_long_weeks():
    from app.tools.registry import run_tool

    short = run_tool("check_minimum_wage", {"weekly_hours": 10})["error"]
    assert "주휴시간 포함" not in short and "주휴시간 없이" in short
    long = run_tool("check_minimum_wage", {"weekly_hours": 52})["error"]
    assert "209시간" in long and "12시간은 연장근로" in long
