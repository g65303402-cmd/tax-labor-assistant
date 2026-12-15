"""세무 일정: 오늘부터 다가오는 신고·납부·제출 기한 목록.

기한이 토·일·공휴일(대체공휴일 포함)·근로자의 날이면 다음 날로 미룬다 (국세기본법 제5조 ①).
공휴일 목록은 data/tax/holidays.csv. 임시공휴일은 반영하지 않는다.
"""
from __future__ import annotations

import calendar
import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

from app.tools.tax_rates import BASIS_LABEL, TAX_DATA_DIR

HOLIDAY_FILE = TAX_DATA_DIR / "holidays.csv"


@lru_cache(maxsize=1)
def load_holidays() -> frozenset[date]:
    """공휴일 목록을 읽는다. 파일이 없으면 빈 집합 (주말만 미룬다)."""
    if not HOLIDAY_FILE.exists():
        return frozenset()
    with HOLIDAY_FILE.open(encoding="utf-8") as f:
        return frozenset(date.fromisoformat(row["date"]) for row in csv.DictReader(f))


def shift_deadline(day: date, holidays: frozenset[date] | None = None) -> date:
    """기한이 토·일·공휴일이면 그다음 날로 옮긴다 (국세기본법 제5조 ①)."""
    holidays = load_holidays() if holidays is None else holidays
    while day.weekday() >= 5 or day in holidays:
        day += timedelta(days=1)
    return day


HOLIDAY_GAP_NOTE = "공휴일 목록(data/tax/holidays.csv) 범위 밖의 기한은 주말만 반영했습니다. 홈택스에서 한 번 더 확인하세요."


def holiday_gap_note(*days: date, holidays: frozenset[date] | None = None) -> str | None:
    """기한 중 공휴일 목록이 덮지 않는 날(목록 첫날 이전, 마지막 해 이후)이 있으면 안내 문구를 돌려준다 (QA 지적)."""
    holidays = load_holidays() if holidays is None else holidays
    if not holidays:
        return HOLIDAY_GAP_NOTE
    first, last_year = min(holidays), max(d.year for d in holidays)
    return HOLIDAY_GAP_NOTE if any(d < first or d.year > last_year for d in days) else None


def _last_day(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _prev_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _add_months(day: date, months: int) -> date:
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


@dataclass
class TaxEvent:
    date: str
    original_date: str
    title: str
    who: str
    legal_basis: str
    shifted: bool


@dataclass
class TaxCalendarResult:
    basis_label: str
    from_date: str
    to_date: str
    events: list[TaxEvent] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _raw_events(
    years: list[int],
    taxpayer_type: str | None,
    has_employees: bool,
    has_freelancers: bool,
    semiannual_withholding: bool,
) -> list[tuple[date, str, str, str]]:
    """(법정일, 제목, 대상, 근거) 목록을 연도별로 만든다."""
    events: list[tuple[date, str, str, str]] = []
    pays = has_employees or has_freelancers
    for y in years:
        if pays:
            if semiannual_withholding:
                events.append((date(y, 1, 10), f"{y - 1}년 7~12월분 원천세 신고·납부 (반기 납부)", "반기 납부 승인 사업자", "소득세법 제128조 제2항"))
                events.append((date(y, 7, 10), f"{y}년 1~6월분 원천세 신고·납부 (반기 납부)", "반기 납부 승인 사업자", "소득세법 제128조 제2항"))
            else:
                for m in range(1, 13):
                    py, pm = _prev_month(y, m)
                    label = f"{py}년 {pm}월분" if py != y else f"{pm}월분"
                    events.append((date(y, m, 10), f"{label} 원천세 신고·납부", "직원·프리랜서에게 급여를 준 사업자", "소득세법 제128조 제1항"))
            events.append((date(y, 3, 10), f"{y - 1}년 근로·사업소득 지급명세서 제출 (연말정산분 원천세 포함)", "직원·프리랜서에게 급여를 준 사업자", "소득세법 제164조"))
        if has_freelancers:
            for m in range(1, 13):
                py, pm = _prev_month(y, m)
                events.append((_last_day(y, m), f"{py}년 {pm}월 지급분 사업소득 간이지급명세서 제출", "프리랜서에게 보수를 준 사업자", "소득세법 제164조의3"))
        if has_employees:
            if y <= 2026:  # 상용근로소득은 2026년까지 반기 제출
                events.append((date(y, 7, 31), f"{y}년 상반기 근로소득 간이지급명세서 제출", "직원을 둔 사업자", "소득세법 제164조의3"))
            if y == 2027:
                events.append((date(2027, 1, 31), "2026년 하반기 근로소득 간이지급명세서 제출", "직원을 둔 사업자", "소득세법 제164조의3"))
            if y >= 2027:  # 2027년 1월 지급분부터 매월 (다음 달 말일)
                for m in range(2, 13):
                    events.append((_last_day(y, m), f"{m - 1}월 지급분 근로소득 간이지급명세서 제출", "직원을 둔 사업자", "소득세법 제164조의3"))
            if y >= 2028:
                events.append((date(y, 1, 31), f"{y - 1}년 12월 지급분 근로소득 간이지급명세서 제출", "직원을 둔 사업자", "소득세법 제164조의3"))
        if taxpayer_type in (None, "general"):
            events.append((date(y, 1, 25), f"부가가치세 {y - 1}년 2기 확정신고·납부 (일반과세자)", "일반과세자", "부가가치세법 제49조 제1항"))
            events.append((date(y, 4, 25), f"부가가치세 {y}년 1기 예정고지 납부 (개인 일반과세자)", "고지서를 받은 개인 일반과세자", "부가가치세법 제48조 제3항"))
            events.append((date(y, 7, 25), f"부가가치세 {y}년 1기 확정신고·납부 (일반과세자)", "일반과세자", "부가가치세법 제49조 제1항"))
            events.append((date(y, 10, 25), f"부가가치세 {y}년 2기 예정고지 납부 (개인 일반과세자)", "고지서를 받은 개인 일반과세자", "부가가치세법 제48조 제3항"))
        if taxpayer_type in (None, "simplified"):
            events.append((date(y, 1, 25), f"부가가치세 {y - 1}년 확정신고·납부 (간이과세자)", "간이과세자", "부가가치세법 제67조"))
            events.append((date(y, 7, 25), f"부가가치세 {y}년 예정부과 납부 (간이과세자)", "고지서를 받은 간이과세자", "부가가치세법 제66조"))
        events.append((date(y, 5, 31), f"{y - 1}년 귀속 종합소득세 확정신고·납부", "사업소득이 있는 개인 (성실신고확인 대상은 6월 30일)", "소득세법 제70조 제1항"))
    return events


def tax_calendar(
    months_ahead: int = 3,
    taxpayer_type: str | None = None,
    has_employees: bool = True,
    has_freelancers: bool = False,
    semiannual_withholding: bool = False,
    today: date | None = None,
) -> TaxCalendarResult:
    """오늘부터 months_ahead개월 안의 세무 기한을 날짜순으로 돌려준다. today는 테스트용 내부 인자."""
    if isinstance(months_ahead, bool) or not isinstance(months_ahead, int) or not 1 <= months_ahead <= 12:
        raise ValueError("months_ahead는 1~12 사이 정수여야 합니다.")
    if taxpayer_type not in (None, "general", "simplified"):
        raise ValueError("taxpayer_type은 general(일반과세자) 또는 simplified(간이과세자)여야 합니다.")
    for name, value in (("has_employees", has_employees), ("has_freelancers", has_freelancers), ("semiannual_withholding", semiannual_withholding)):
        if not isinstance(value, bool):
            raise ValueError(f"{name}은(는) true 또는 false여야 합니다.")  # noqa: TRY004 (run_tool이 ValueError를 인자 오류로 안내)
    start = today or date.today()
    end = _add_months(start, months_ahead)
    holidays = load_holidays()
    found: list[TaxEvent] = []
    for original, title, who, basis in _raw_events([start.year - 1, start.year, start.year + 1], taxpayer_type, has_employees, has_freelancers, semiannual_withholding):
        due = shift_deadline(original, holidays)
        if start <= due <= end:  # 오늘이 기한 당일이면 포함
            found.append(TaxEvent(due.isoformat(), original.isoformat(), title, who, basis, due != original))
    found.sort(key=lambda e: (e.date, e.title))
    notes = ["토·일·공휴일(대체공휴일·근로자의 날 포함)이면 다음 날로 옮겼습니다. 임시공휴일은 반영하지 않았으니 홈택스에서 한 번 더 확인하세요."]
    if gap := holiday_gap_note(*(date.fromisoformat(e.original_date) for e in found), holidays=holidays):
        notes.append(gap)
    if taxpayer_type is None:
        notes.append("과세 유형(일반·간이)을 몰라 부가가치세 일정을 둘 다 넣었습니다.")
    return TaxCalendarResult(BASIS_LABEL, start.isoformat(), end.isoformat(), found, notes)


TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "tax_calendar",
        "description": "오늘부터 다가오는 세무 신고·납부·제출 기한(원천세, 부가세, 종합소득세, 지급명세서)을 알려준다.",
        "parameters": {
            "type": "object",
            "properties": {
                "months_ahead": {"type": "integer", "description": "몇 개월 앞까지 볼지 (1~12, 기본 3)"},
                "taxpayer_type": {"type": "string", "enum": ["general", "simplified"], "description": "부가세 과세 유형. 모르면 넣지 않는다"},
                "has_employees": {"type": "boolean", "description": "직원이 있는지 (기본 true)"},
                "has_freelancers": {"type": "boolean", "description": "프리랜서(3.3%)에게 보수를 주는지 (기본 false)"},
                "semiannual_withholding": {"type": "boolean", "description": "원천세 반기 납부 승인을 받았는지 (기본 false)"},
            },
        },
    },
}
