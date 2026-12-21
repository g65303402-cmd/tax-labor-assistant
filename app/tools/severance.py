"""퇴직금 대상 여부와 금액 (근로자퇴직급여 보장법 제3조·제4조·제8조·제9조, 근로기준법 제2조).

모델이 검색 없이 "5인 미만은 퇴직금 의무가 없다"(틀림)고 답한 사례가 있어 판단과 계산을 도구로 옮겼다.
퇴직급여법은 근로자를 쓰는 **모든 사업**에 적용된다(제3조). 사업장 규모는 판단에 쓰지 않는다.
표준 라이브러리만 사용한다.

규칙
- 대상: 계속근로 1년 이상 + 4주 평균 1주 소정근로시간 15시간 이상 (제4조 제1항)
- 금액: 1일 평균임금 × 30일 × (재직일수 ÷ 365) (제8조 제1항)
- 1일 평균임금: 퇴직일 이전 3개월 임금 총액(+ 연간 상여금 × 3/12) ÷ 그 3개월의 총일수 (근로기준법 제2조 제1항 제6호)
  평균임금이 통상임금보다 적으면 통상임금을 쓴다(같은 조 제2항) → 통상임금을 받지 않으므로 안내만 한다
- 지급: 퇴직일부터 14일 이내 (제9조 제1항), 원칙적으로 근로자의 IRP 계좌로 이전 (제9조 제2항)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

DAYS_PER_YEAR = 365
ASSUMED_3_MONTH_DAYS = 92  # 퇴직일을 모를 때. 실제로는 89~92일


GENERAL_RULES = (
    "퇴직금은 계속근로 1년 이상이고 4주 평균 주 15시간 이상 일한 근로자가 퇴직하면 받는다 (근로자퇴직급여 보장법 제4조). "
    "사업장 규모와 관계없이 5인 미만 사업장도 적용된다 (같은 법 제3조). "
    "금액은 1일 평균임금 × 30일 × (재직일수 ÷ 365)이고 (제8조), 1일 평균임금은 퇴직일 이전 3개월 임금 총액을 그 기간의 일수로 나눈 값이다 "
    "(근로기준법 제2조). 퇴직일부터 14일 이내에 지급해야 한다 (제9조)."
)


@dataclass
class SeverancePayResult:
    eligible: bool | None  # None: 근속 기간을 몰라 판단하지 않음 (일반 규칙만 안내)
    reason: str
    service_days: int
    average_daily_wage: int
    severance_pay: int
    payment_deadline: str
    explanation: str  # LLM이 계산식·이유를 지어내지 않도록 도구가 정한 문장
    notes: list = field(default_factory=list)
    legal_basis: str = "근로자퇴직급여 보장법 제3조·제4조·제8조·제9조, 근로기준법 제2조"


def one_year_end(start: date) -> date:
    """입사일부터 센 1년이 끝나는 날 (민법 제157조·제160조: 초일 산입, 1년 뒤 해당일의 전날 만료,
    해당일이 없으면 그 달 말일 만료). 예: 2023-03-01 → 2024-02-29, 2024-02-29 → 2025-02-28.

    재직 일수 365일로 판정하면 2월 29일이 낀 해에 1년을 다 채우지 않은 사람도 대상이 된다 (QA 지적).
    주의: 민법 원문은 저장소(data/raw)에 없어 조문 대조를 하지 못했다. 근로기준법·퇴직급여법에 기간 계산 규정이
    없어 민법을 따른다는 일반 해석에 근거한다.
    """
    try:
        return date(start.year + 1, start.month, start.day) - timedelta(days=1)
    except ValueError:  # 2월 29일 입사 → 다음 해 2월에 해당일이 없음 → 2월 말일
        return date(start.year + 1, 2, 28)


def _minus_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 - months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):  # 31일이 없는 달은 말일로
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError("날짜 계산 오류")


def severance_pay(
    weekly_hours: float = 40,
    start_date: str = "",
    last_work_date: str = "",
    service_months: int | None = None,
    monthly_wage: int | None = None,
    wages_last_3_months: int | None = None,
    annual_bonus: int = 0,
    employees: int | None = None,
) -> SeverancePayResult:
    """퇴직금 대상 여부와 금액.

    - weekly_hours: 1주 소정근로시간
    - start_date / last_work_date: 입사일·마지막 근무일 (YYYY-MM-DD). 알면 정확히 계산한다
    - service_months: 날짜를 모를 때 계속근로 개월 수 (근사)
    - monthly_wage: 최근 3개월의 월 임금(세전). wages_last_3_months(3개월 총액)를 주면 그것을 쓴다
    - annual_bonus: 연간 상여금 (3/12만큼 평균임금에 넣는다)
    - employees: 받기만 하고 판단에 쓰지 않는다 (퇴직금은 사업장 규모와 무관)
    """
    if weekly_hours <= 0:
        raise ValueError("주 소정근로시간은 0보다 커야 합니다.")
    notes = ["퇴직금은 사업장 규모와 관계없이 적용됩니다. 5인 미만 사업장도 지급해야 합니다 (퇴직급여법 제3조)."]
    if employees is not None and employees < 5:
        notes.append(f"상시 {employees}명이어도 퇴직금 의무는 같습니다. 5인 미만 예외는 연차·가산수당 등 근로기준법 일부 규정에만 해당합니다.")

    retire = None
    if start_date and last_work_date:
        start, last = date.fromisoformat(start_date), date.fromisoformat(last_work_date)
        if last < start:
            raise ValueError("마지막 근무일이 입사일보다 앞섭니다.")
        service_days = (last - start).days + 1
        retire = last + timedelta(days=1)  # 퇴직일 = 마지막 근무일 다음 날
        year_end = one_year_end(start)
        full_year = last >= year_end
        short_reason = f"입사일 {start} 기준 1년은 {year_end}까지 근무해야 채워지는데, 마지막 근무일이 {last}입니다"
    elif service_months is not None:
        if service_months < 0:
            raise ValueError("근속 개월은 0 이상이어야 합니다.")
        service_days = round(service_months * DAYS_PER_YEAR / 12)
        full_year = service_months >= 12
        short_reason = f"근속 {service_months}개월로 12개월 미만입니다"
        notes.append(f"입사일·퇴사일을 몰라 {service_months}개월을 {service_days}일로 근사했습니다. 날짜를 알면 정확해집니다.")
    else:
        # "퇴직금은 어떻게 계산해요?" 같은 일반 질문: 오류 대신 정해진 규칙 문장을 준다 (LLM이 조문을 지어낸 사례가 있었다)
        return SeverancePayResult(
            None, "근속 기간을 몰라 대상 여부는 판단하지 않았습니다. 특정 직원에 대해 물었다면 근속 기간과 월급을 물어본다.",
            0, 0, 0, "퇴직일부터 14일 이내", GENERAL_RULES, notes,
        )

    deadline = (retire + timedelta(days=14)).isoformat() if retire else "퇴직일부터 14일 이내"
    if not full_year:
        return SeverancePayResult(
            False, "계속근로기간이 1년 미만이라 퇴직금 대상이 아닙니다 (퇴직급여법 제4조 제1항).", service_days, 0, 0, "-",
            f"{short_reason}. 계속근로 1년 미만이라 퇴직금이 생기지 않습니다.", notes,
        )
    if weekly_hours < 15:
        return SeverancePayResult(
            False, "4주 평균 1주 소정근로시간이 15시간 미만이라 퇴직금 대상이 아닙니다 (퇴직급여법 제4조 제1항).", service_days, 0, 0, "-",
            f"주 {weekly_hours:g}시간 근무로 15시간 미만이라 근속이 1년을 넘어도 퇴직금이 생기지 않습니다.", notes,
        )

    reason = f"계속근로 1년 이상(재직 {service_days}일), 주 {weekly_hours:g}시간으로 퇴직금 대상입니다."
    if wages_last_3_months is None and monthly_wage is None:
        notes.append("금액을 계산하려면 최근 3개월 임금(월급)이 필요합니다.")
        return SeverancePayResult(True, reason, service_days, 0, 0, deadline, reason + " 금액은 최근 3개월 임금을 알려주면 계산됩니다.", notes)

    total_3m = wages_last_3_months if wages_last_3_months is not None else monthly_wage * 3
    if retire:
        days_3m = (retire - _minus_months(retire, 3)).days
    else:
        days_3m = ASSUMED_3_MONTH_DAYS
        notes.append(f"퇴직일을 몰라 직전 3개월을 {ASSUMED_3_MONTH_DAYS}일로 계산했습니다 (실제 89~92일).")
    bonus_part = annual_bonus * 3 // 12
    avg_daily = (total_3m + bonus_part) // days_3m
    pay = avg_daily * 30 * service_days // DAYS_PER_YEAR
    notes.append("평균임금이 통상임금보다 적으면 통상임금으로 계산해야 합니다 (근로기준법 제2조 제2항).")
    notes.append("퇴직금은 원칙적으로 근로자의 개인형퇴직연금(IRP) 계좌로 이전해 지급합니다 (퇴직급여법 제9조 제2항, 55세 이후 퇴직 등 예외).")
    explanation = (
        f"1일 평균임금 = (최근 3개월 임금 {total_3m:,}원"
        + (f" + 상여금 3개월분 {bonus_part:,}원" if bonus_part else "")
        + f") ÷ {days_3m}일 = {avg_daily:,}원, "
        f"퇴직금 = {avg_daily:,}원 × 30일 × (재직 {service_days}일 ÷ 365) = {pay:,}원"
    )
    return SeverancePayResult(True, reason, service_days, avg_daily, pay, deadline, explanation, notes)


TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "severance_pay",
        "description": (
            "퇴직금 대상 여부와 금액을 계산한다. 퇴직금 질문은 직접 판단하지 말고 이 도구를 쓴다. "
            "퇴직금은 사업장 규모(5인 미만 여부)와 관계없이 적용되므로 근로자 수를 묻지 않는다. "
            "근속 기간과 주 근로시간만 있으면 대상 여부를 판단하고, 월급까지 있으면 금액도 계산한다. "
            "주 15시간 미만이면 다른 정보 없이 바로 부른다(대상 아님). '1년 넘게', '2년 넘게'처럼 분명히 1년 이상이면 "
            "되묻지 말고 그 기간(예: 13개월)으로 바로 부른다. '거의 1년', '1년쯤'처럼 1년 전후가 애매하면 근속 기간을 묻는다. "
            "대략적인 기간으로 금액을 냈으면 실제 근속 기간에 따라 달라진다고 덧붙인다. "
            "'퇴직금은 어떻게 계산해요?' 같은 일반 질문은 인자 없이 호출하면 법정 규칙(explanation)을 돌려준다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "weekly_hours": {
                    "type": "number",
                    "description": "1주 소정근로시간. 질문에 나오면 그 값, 안 나오면 40",
                },
                "start_date": {"type": "string", "description": "입사일 YYYY-MM-DD (사용자가 날짜를 말한 경우)"},
                "last_work_date": {"type": "string", "description": "마지막 근무일(근로계약 종료일) YYYY-MM-DD (사용자가 날짜를 말한 경우). 퇴직일(마지막 근무일 다음 날)이 아니다"},
                "service_months": {"type": "integer", "description": "날짜 대신 근속 기간만 말하면 개월 수 (예: 1년 2개월 → 14)"},
                "monthly_wage": {"type": "integer", "description": "최근 월급(세전, 원). 모르면 생략"},
                "wages_last_3_months": {"type": "integer", "description": "최근 3개월 임금 총액(원). 사용자가 말한 경우에만"},
                "annual_bonus": {"type": "integer", "description": "연간 상여금(원). 사용자가 말한 경우에만"},
                "employees": {"type": "integer", "description": "상시 근로자 수. 판단에는 쓰지 않는다 (퇴직금은 규모와 무관)"},
            },
            "required": [],
        },
    },
}
