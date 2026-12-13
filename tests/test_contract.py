import pytest

from app.tools.contract import generate_employment_contract
from app.tools.registry import run_tool

BASE = {
    "employer_name": "행복카페",
    "employee_name": "홍길동",
    "start_date": "2026-12-01",
    "workplace": "서울 마포구 행복카페",
    "job_description": "음료 제조, 매장 관리",
    "work_days": ["월", "화", "수", "목", "금"],
    "start_time": "09:00",
    "end_time": "18:00",
    "break_minutes": 60,
    "wage_amount": 10_320,
    "pay_day": 10,
    "employees": 3,
}


def make(**overrides):
    return generate_employment_contract(**{**BASE, **overrides})


def test_full_time_contract_is_ready_without_warnings():
    r = make()
    assert r.ready and r.missing_fields == [] and r.warnings == []
    assert r.summary["daily_hours"] == 8 and r.summary["weekly_hours"] == 40
    assert "홍길동" in r.contract_markdown and "10,320원" in r.contract_markdown
    assert "단시간" not in r.contract_markdown


def test_missing_fields_are_listed_for_follow_up_question():
    r = generate_employment_contract(employer_name="행복카페", wage_amount=11_000)
    assert not r.ready and r.contract_markdown == ""
    assert "근로자 이름" in r.missing_fields and "임금 지급일" in r.missing_fields


def test_zero_employees_is_valid_but_none_is_missing():
    assert make(employees=0).ready
    assert "상시 근로자 수(이번에 뽑는 직원 포함, 사장님 제외)" in make(employees=None).missing_fields


def test_fixed_term_requires_end_date():
    assert any(m.startswith("근로 종료일") for m in make(contract_type="fixed_term").missing_fields)
    assert "기간의 정함이 있는" in make(end_date="2027-05-31").contract_markdown  # 종료일만 줘도 기간제로 본다


def test_short_break_warns():
    r = make(break_minutes=30)  # 09~18시, 휴게 30분 → 8.5시간 근무인데 1시간 미만
    assert any("제54조" in w for w in r.warnings)


def test_below_minimum_wage_warns_hourly_and_monthly():
    assert any("최저임금" in w for w in make(wage_amount=9_000).warnings)
    monthly = make(wage_type="monthly", wage_amount=2_000_000)
    assert any("최저 월급 2,156,880원" in w for w in monthly.warnings)


def test_small_workplace_has_no_annual_leave_or_overtime_premium():
    r = make(employees=4)
    assert not r.summary["annual_leave_applies"]
    assert "5인 미만" in r.contract_markdown


def test_overtime_warning_only_for_five_or_more():
    long_day = {"end_time": "20:00"}  # 휴게 1시간 빼고 10시간
    assert any("연장근로" in w for w in make(employees=5, **long_day).warnings)
    assert not any("연장근로" in w for w in make(employees=4, **long_day).warnings)


def test_part_time_under_15h_has_no_weekly_holiday():
    r = make(work_days=["토", "일"], start_time="10:00", end_time="16:30", break_minutes=30)  # 6시간 × 2일
    assert r.summary["weekly_hours"] == 12 and r.summary["weekly_holiday_hours"] == 0
    assert "단시간 근로계약서" in r.contract_markdown
    assert "15시간 미만" in r.contract_markdown


def test_weekly_holiday_on_work_day_warns():
    assert any("주휴일" in w for w in make(work_days=["월", "화", "수", "목", "금", "토", "일"], weekly_holiday="일").warnings)


def test_overnight_shift():
    r = make(start_time="22:00", end_time="06:00", break_minutes=60)
    assert r.summary["daily_hours"] == 7


def test_fixed_term_over_two_years_warns():
    r = make(contract_type="fixed_term", end_date="2029-01-01")
    assert any("기간제법 제4조" in w for w in r.warnings)


@pytest.mark.parametrize("bad", [{"work_days": ["월요일"]}, {"pay_day": 40}, {"start_date": "12월 1일"}])
def test_bad_input_becomes_tool_error(bad):
    assert "error" in run_tool("generate_employment_contract", {**BASE, **bad})


def test_weekly_holiday_defaults_to_a_day_off():
    weekend = make(work_days=["토", "일"], start_time="09:00", end_time="18:00")
    assert "매주 월요일" in weekend.contract_markdown
    assert not any("주휴일" in w for w in weekend.warnings)
    assert "매주 일요일" in make().contract_markdown


def test_agent_merges_contract_draft_across_turns():
    from app.agent import _merge_draft

    turn1 = _merge_draft({}, {"employee_name": "이민수", "work_days": ["토", "일"], "employer_name": ""})
    assert turn1 == {"employee_name": "이민수", "work_days": ["토", "일"]}  # 빈 값은 저장하지 않는다
    turn2 = _merge_draft(turn1, {"employer_name": "행복카페", "work_days": []})
    assert turn2 == {"employee_name": "이민수", "work_days": ["토", "일"], "employer_name": "행복카페"}  # 빈 값이 이전 값을 지우지 않는다


def test_facts_explain_why_benefits_do_not_apply():
    facts = make(work_days=["토", "일"], start_time="10:00", end_time="18:00", employees=3).summary["facts"]
    assert any("15시간 미만" in f and "제18조" in f for f in facts)
    assert any("5인 미만" in f and "제11조" in f for f in facts)


def test_workplace_split_from_employer_name_in_parentheses():
    r = make(employer_name="다온마트(대전 서구)", workplace="")
    assert r.ready and "**다온마트**" in r.contract_markdown and "근무 장소**: 대전 서구" in r.contract_markdown
    kept = make(employer_name="행복카페(합정점)", workplace="서울 마포구")  # 근무 장소를 따로 줬으면 건드리지 않는다
    assert "**행복카페(합정점)**" in kept.contract_markdown
