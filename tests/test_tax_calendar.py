"""세무 일정: 기한 이월(국세기본법 제5조, 공휴일 포함)과 일정 조건."""
from datetime import date

import pytest

from app.tools.registry import run_tool
from app.tools.tax_calendar import shift_deadline, tax_calendar

TODAY = date(2026, 12, 16)


def _dates(r) -> dict[str, str]:
    return {e.title: e.date for e in r.events}


def test_three_months_with_freelancers() -> None:
    r = tax_calendar(months_ahead=3, has_freelancers=True, today=TODAY)
    events = {(e.date, e.original_date, e.title) for e in r.events}
    assert ("2027-01-11", "2027-01-10", "2026년 12월분 원천세 신고·납부") in events
    assert any(d == "2027-01-25" and "부가가치세" in t for d, _, t in events)
    assert ("2027-02-01", "2027-01-31", "2026년 12월 지급분 사업소득 간이지급명세서 제출") in events
    assert any(d == "2027-02-10" and "원천세" in t for d, _, t in events)
    assert any(d == "2027-03-10" and "지급명세서" in t for d, _, t in events)
    assert [e.date for e in r.events] == sorted(e.date for e in r.events)
    assert next(e for e in r.events if e.date == "2027-01-11").shifted


def test_holiday_shifts_2027() -> None:
    r = tax_calendar(months_ahead=12, today=TODAY)
    d = _dates(r)
    assert d["1월 지급분 근로소득 간이지급명세서 제출"] == "2027-03-02"  # 2/28(일) → 3/1 삼일절 → 3/2
    assert d["9월분 원천세 신고·납부"] == "2027-10-12"  # 10/10(일) → 10/11 대체공휴일 → 10/12
    assert d["부가가치세 2027년 1기 예정고지 납부 (개인 일반과세자)"] == "2027-04-26"
    assert d["부가가치세 2027년 1기 확정신고·납부 (일반과세자)"] == "2027-07-26"
    assert shift_deadline(date(2027, 1, 10), frozenset()) == date(2027, 1, 11)


def test_conditions() -> None:
    none = tax_calendar(months_ahead=12, has_employees=False, has_freelancers=False, today=TODAY)
    assert not any("원천세" in e.title or "지급명세서" in e.title for e in none.events)
    semi = tax_calendar(months_ahead=12, semiannual_withholding=True, today=TODAY)
    assert {e.date[5:7] for e in semi.events if "원천세 신고" in e.title} <= {"01", "07"}
    assert not any("중간예납" in e.title for e in tax_calendar(months_ahead=12, today=TODAY).events)


def test_today_inclusive_and_notes() -> None:
    r = tax_calendar(months_ahead=1, today=date(2027, 1, 11))
    assert r.events[0].date == "2027-01-11"
    assert any("임시공휴일은 반영하지 않았" in n for n in r.notes)


@pytest.mark.parametrize("months", [0, 13, "3", True])
def test_months_ahead_errors(months: object) -> None:
    assert "error" in run_tool("tax_calendar", {"months_ahead": months})


def test_internal_today_is_not_accepted_from_llm() -> None:
    r = run_tool("tax_calendar", {"months_ahead": 1, "today": "2030-01-01"})
    assert "error" not in r and r["from_date"] == date.today().isoformat()


def test_holiday_gap_note_outside_list():
    """공휴일 목록 범위 밖(2026-12-25 이전, 2028년 이후) 기한에는 안내 문구가 붙는다 (QA 지적)."""
    from datetime import date

    from app.tools.business_tax import freelancer_withholding, vat_estimate
    from app.tools.tax_calendar import HOLIDAY_GAP_NOTE, holiday_gap_note

    assert holiday_gap_note(date(2027, 3, 1)) is None
    assert holiday_gap_note(date(2026, 3, 1)) == HOLIDAY_GAP_NOTE
    assert holiday_gap_note(date(2028, 1, 10)) == HOLIDAY_GAP_NOTE
    assert HOLIDAY_GAP_NOTE in freelancer_withholding(100_000, pay_date="2026-01-15").notes
    assert HOLIDAY_GAP_NOTE not in freelancer_withholding(100_000, pay_date="2026-12-20").notes
    assert HOLIDAY_GAP_NOTE in vat_estimate("general", sales=1_000, period="2025-2").notes
    assert HOLIDAY_GAP_NOTE not in vat_estimate("general", sales=1_000, period="2026-2").notes
