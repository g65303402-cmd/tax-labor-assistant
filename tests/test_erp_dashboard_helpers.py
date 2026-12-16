"""3-3 단계 화면 도우미: D-day, 세무 일정 인자·묶음·안내, 계약서 미작성, 미확정 급여 달, AI 상담 배지, 숫자 카드 길이."""
from datetime import UTC, date, datetime

from app.employee_context import defaults_for
from app.tools.registry import ALLOWED_ARGS
from app.tools.tax_calendar import HOLIDAY_GAP_NOTE
from ui.erp_helpers import (
    EMPLOYEE_ARG_LABELS,
    context_badge,
    context_note,
    d_day,
    d_day_label,
    date_label,
    employees_without_contract,
    group_events_by_month,
    kst_today,
    payroll_months_until,
    shifted_note,
    split_notes,
    stat_size,
    tax_calendar_args,
    unfinalized_months,
    upcoming_events,
)

TODAY = date(2026, 12, 16)
EMP = {"id": 1, "name": "김하늘", "employment_type": "employee", "termination_date": None}
PART = {"id": 2, "name": "이알바", "employment_type": "part_time", "termination_date": None}
FREE = {"id": 3, "name": "박프리", "employment_type": "freelancer", "termination_date": None}
GONE = {"id": 4, "name": "최퇴사", "employment_type": "employee", "termination_date": "2026-10-31"}


# ---------- D-day ----------
def test_d_day_and_labels():
    assert d_day("2026-12-16", TODAY) == 0 and d_day_label(0) == "오늘"
    assert d_day(date(2026, 12, 19), TODAY) == 3 and d_day_label(3) == "D-3"
    assert d_day("2026-12-14", TODAY) == -2 and d_day_label(-2) == "2일 지남"
    assert d_day("아님", TODAY) is None and d_day_label(None) == "-"


def test_d_day_changes_once_at_kst_midnight():
    """KST 23:59 → 00:01에 정확히 하루 바뀐다. UTC로는 같은 날(15일 14:59 → 15:01)이어도."""
    before = kst_today(datetime(2026, 12, 15, 14, 59, tzinfo=UTC))  # KST 12-15 23:59
    after = kst_today(datetime(2026, 12, 15, 15, 1, tzinfo=UTC))  # KST 12-16 00:01
    assert d_day("2026-12-20", before) - d_day("2026-12-20", after) == 1


def test_date_label_has_weekday():
    assert date_label("2026-12-10") == "12월 10일 (목)"
    assert date_label(None) == "-"


# ---------- 세무 일정 인자 ----------
def test_tax_calendar_args_from_business_and_employees():
    args = tax_calendar_args({"configured": True, "tax_type": "simplified"}, [EMP, FREE], months_ahead=2, today=TODAY)
    assert args == {"months_ahead": 2, "has_employees": True, "has_freelancers": True, "taxpayer_type": "simplified"}
    # 사업장 미등록·과세 유형 없음 → taxpayer_type 생략 (도구가 일반·간이 모두)
    assert "taxpayer_type" not in tax_calendar_args({"configured": False}, [EMP], today=TODAY)
    assert "taxpayer_type" not in tax_calendar_args({"configured": True, "tax_type": None}, [EMP], today=TODAY)
    # 퇴사자·프리랜서만 → 직원 없음
    only = tax_calendar_args(None, [GONE, FREE], today=TODAY)
    assert only["has_employees"] is False and only["has_freelancers"] is True
    # 인자 이름은 모두 도구 스키마에 있다
    assert set(args) <= ALLOWED_ARGS["tax_calendar"]


def test_tax_calendar_args_overrides():
    base = {"configured": True, "tax_type": "general"}
    args = tax_calendar_args(base, [EMP], taxpayer_type="unknown", has_employees=False, semiannual_withholding=True,
                             has_freelancers=None, today=TODAY)
    assert "taxpayer_type" not in args and args["has_employees"] is False
    assert args["semiannual_withholding"] is True and args["has_freelancers"] is False  # None은 무시
    assert tax_calendar_args(base, [EMP], taxpayer_type="simplified", today=TODAY)["taxpayer_type"] == "simplified"


def _ev(day: str, title: str = "원천세", shifted: bool = False, original: str | None = None) -> dict:
    return {"date": day, "original_date": original or day, "title": title, "who": "사업자", "legal_basis": "법",
            "shifted": shifted}


def test_upcoming_events_sorted_with_today_and_limit():
    events = [_ev("2027-01-12"), _ev("2026-12-15"), _ev("2026-12-16", "오늘 기한"), _ev("2026-12-31")]
    out = upcoming_events(events, TODAY)
    assert [e["date"] for e in out] == ["2026-12-16", "2026-12-31", "2027-01-12"]  # 지난 기한 빠짐
    assert out[0]["days"] == 0
    assert len(upcoming_events(events, TODAY, limit=2)) == 2
    assert upcoming_events(None, TODAY) == []


def test_group_events_by_month_keeps_order():
    events = upcoming_events([_ev("2026-12-31"), _ev("2027-01-12"), _ev("2027-01-26"), _ev("2026-12-16")], TODAY)
    groups = group_events_by_month(events)
    assert [label for label, _ in groups] == ["2026년 12월", "2027년 1월"]
    assert [len(items) for _, items in groups] == [2, 2]


def test_shifted_note_and_holiday_gap_notes():
    assert shifted_note(_ev("2027-01-11")) is None
    note = shifted_note(_ev("2027-01-11", shifted=True, original="2027-01-10"))
    assert "원래 기한 1월 10일 (일)" in note and "이월" in note
    gap, other = split_notes(["임시공휴일은 반영하지 않았으니 확인하세요.", HOLIDAY_GAP_NOTE])
    assert gap == [HOLIDAY_GAP_NOTE] and len(other) == 1
    assert split_notes(None) == ([], [])


# ---------- 계약서 미작성·미확정 급여 ----------
def test_employees_without_contract_excludes_freelancer_and_retired():
    contracts = [{"id": 9, "employee_id": 2}]
    out = employees_without_contract([EMP, PART, FREE, GONE], contracts, TODAY)
    assert [e["id"] for e in out] == [1]
    assert employees_without_contract([], [], TODAY) == []


def test_payroll_months_and_unfinalized():
    assert payroll_months_until(TODAY)[0] == "2026-03" and payroll_months_until(TODAY)[-1] == "2026-12"
    assert payroll_months_until(date(2026, 5, 1)) == ["2026-03", "2026-04", "2026-05"]
    assert payroll_months_until(date(2027, 2, 1))[-1] == "2026-12"  # 2027년 이후는 12월까지
    payrolls = [{"year_month": "2026-11", "status": "draft"}, {"year_month": "2026-10", "status": "finalized"},
                {"year_month": "2026-09", "status": "draft"}, {"year_month": "2026-12", "status": "none"}]
    assert unfinalized_months(payrolls) == ["2026-09", "2026-11"]


# ---------- AI 상담 배지 ----------
def test_context_badge_labels():
    used = {"employee_id": 1, "fields": ["monthly_wage", "dependents", "children"], "note": None}
    assert context_badge(used) == "등록 정보 사용: 월급·가족 수·자녀 수"
    assert context_badge({"employee_id": 1, "fields": [], "note": None}) is None
    assert context_badge(None) is None
    assert context_badge({"fields": ["unknown_arg"]}) is None  # 내부 인자 이름은 노출하지 않는다
    assert context_note({"employee_id": None, "fields": [], "note": "같은 이름이 여러 명"}) == "같은 이름이 여러 명"
    assert context_note(None) is None


def test_arg_labels_cover_every_employee_context_arg():
    """app.employee_context가 채울 수 있는 모든 인자에 화면 라벨이 있다."""
    worker = {"employment_type": "employee", "wage_type": "hourly", "wage_amount": 11_000, "weekly_hours": 20,
              "hire_date": "2025-01-02", "termination_date": "2026-11-30", "dependents": 1, "children": 0}
    monthly = {**worker, "wage_type": "monthly", "wage_amount": 2_800_000, "nontaxable": 200_000}
    free = {**worker, "employment_type": "freelancer"}
    business = {"employee_count": 4, "company_size": "under_150"}
    used: set[str] = set()
    for tool in ALLOWED_ARGS:
        for e in (worker, monthly, free):
            used |= set(defaults_for(tool, e, business, TODAY))
    assert used <= set(EMPLOYEE_ARG_LABELS)
    assert set(EMPLOYEE_ARG_LABELS) == {"monthly_wage", "nontaxable", "dependents", "children", "company_size",
                                        "weekly_hours", "hourly_wage", "employees", "service_months", "start_date",
                                        "last_work_date", "payment"}


# ---------- 숫자 카드 ----------
def test_stat_size_steps():
    assert stat_size("3명") == "" and stat_size("365,200원") == ""
    assert stat_size("4,583,800원") == "long"
    assert stat_size("12,345,678원") == "xlong"
    assert stat_size("123,456,789원") == "xlong"
    assert stat_size("1,234,567,890원") == "xxlong"
