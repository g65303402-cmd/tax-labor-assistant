"""급여·노무 계산 도구.

LLM은 숫자 계산을 직접 하지 않는다. 계산은 전부 이 모듈의 함수가 담당하고,
LLM은 어떤 함수를 부를지 결정한 뒤 결과를 설명만 한다.

표준 라이브러리만 사용한다 (테스트를 가볍게 유지하기 위해).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from fractions import Fraction

from app.tools.rates import CURRENT, EMPLOYMENT_STABILITY_RATES, Rates

WEEKS_PER_MONTH = 365 / 7 / 12  # 약 4.345주
FULL_TIME_WEEKLY_HOURS = 40


def _won(amount: float) -> int:
    """원 단위 반올림(0.5원은 올림). 파이썬 round()는 0.5를 짝수 쪽으로 보내 '이상 지급' 원칙에 어긋날 수 있다."""
    return int(Decimal(str(amount)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _non_negative(**values: float) -> None:
    bad = [k for k, v in values.items() if v < 0]
    if bad:
        raise ValueError(f"음수는 입력할 수 없습니다: {', '.join(bad)}")


def _premium(base: float, rate: float) -> int:
    """base × rate를 10원 미만 절사. 부동소수점 오차(예: 27000 → 26999.99)를 막기 위해 Decimal 사용."""
    amount = Decimal(str(base)) * Decimal(str(rate))
    return int((amount / 10).to_integral_value(rounding=ROUND_FLOOR) * 10)


# ---------------------------------------------------------------------------
# 주휴수당 (근로기준법 제55조, 시행령 제30조 / 제18조 제3항)
# ---------------------------------------------------------------------------
def weekly_holiday_hours(weekly_hours: float) -> float:
    """1주 소정근로시간에 비례한 주휴시간. 15시간 미만이면 0, 최대 8시간."""
    if weekly_hours < 15:
        return 0.0
    return min(weekly_hours, 40) / 40 * 8


@dataclass
class WeeklyHolidayPayResult:
    eligible: bool
    reason: str
    holiday_hours: float
    weekly_holiday_pay: int
    # 결근으로 0원이어도 "개근했다면 얼마"를 LLM이 직접 계산하지 않도록 도구가 같이 알려준다
    pay_if_attended_all_days: int = 0
    # LLM이 '주휴시간'을 '휴게시간'으로 바꿔 쓰는 등 설명을 틀리게 풀어 쓴 사례가 있어, 계산 근거 문장을 도구가 정한다
    explanation: str = ""
    legal_basis: str = "근로기준법 제55조, 같은 법 시행령 제30조, 제18조 제3항"


def weekly_holiday_pay(
    hourly_wage: float, weekly_hours: float, attended_all_days: bool = True
) -> WeeklyHolidayPayResult:
    _non_negative(hourly_wage=hourly_wage, weekly_hours=weekly_hours)
    if weekly_hours < 15:
        return WeeklyHolidayPayResult(
            False, "1주 소정근로시간이 15시간 미만이면 주휴수당이 없습니다.", 0.0, 0,
            explanation=f"주 {weekly_hours:g}시간 근무로 15시간 미만이라 주휴일·주휴수당이 적용되지 않습니다 (근로기준법 제18조 제3항).",
        )
    hours = weekly_holiday_hours(weekly_hours)
    pay = _won(hourly_wage * hours)
    basis = (
        f"주휴시간 = 주 {min(weekly_hours, 40):g}시간 ÷ 40 × 8시간 = {hours:g}시간, "
        f"주휴수당 = 시급 {hourly_wage:,.0f}원 × 주휴시간 {hours:g}시간 = {pay:,}원"
    )
    if not attended_all_days:
        return WeeklyHolidayPayResult(
            False, "그 주의 소정근로일을 개근하지 않으면 주휴수당이 발생하지 않습니다.", 0.0, 0, pay_if_attended_all_days=pay,
            explanation=f"이번 주는 결근이 있어 0원입니다. 개근했다면 {basis}입니다.",
        )
    return WeeklyHolidayPayResult(
        True, "주 15시간 이상, 개근 조건을 충족합니다.", round(hours, 2), pay, pay_if_attended_all_days=pay, explanation=basis + "."
    )


# ---------------------------------------------------------------------------
# 최저임금 (최저임금법, 고용노동부고시 제2025-47호)
# ---------------------------------------------------------------------------
def monthly_standard_hours(weekly_hours: float) -> int:
    """월 소정근로시간 + 주휴시간 환산 (주 40시간이면 209시간).

    (주 소정근로시간 + 주휴시간) × 365 ÷ 7 ÷ 12를 정수 시간으로 반올림한다. 고용노동부가 주 40시간을 209시간으로
    고시하는 관행과 같다 (근거인 최저임금법 시행령 제5조 원문은 저장소에 없다). 부동소수점 오차 없이 분수로 계산한다.
    """
    week = Fraction(str(weekly_hours))
    full = Fraction(FULL_TIME_WEEKLY_HOURS)  # 정수와 섞여 float가 되지 않게 분수로 맞춘다
    holiday = Fraction(0) if week < 15 else min(week, full) / full * 8
    monthly = (week + holiday) * 365 / 84
    return int(Decimal(monthly.numerator) / Decimal(monthly.denominator) + Decimal("0.5"))


@dataclass
class MinimumWageCheck:
    monthly_wage: int
    monthly_hours: int
    effective_hourly: float
    minimum_hourly: int
    minimum_monthly: int
    compliant: bool
    shortfall_monthly: int
    counted_weekly_hours: float = FULL_TIME_WEEKLY_HOURS  # 최저임금 비교에 넣은 1주 소정근로시간
    notes: list = field(default_factory=list)
    legal_basis: str = "최저임금법 제6조, 고용노동부고시 제2025-47호"


MAX_HOURLY_WAGE = 1_000_000  # 시급 입력 상한 (비현실적인 값·inf 차단)


def _check_minimum_hourly(hourly_wage: float, weekly_hours: float, employees: int | None, rates: Rates) -> MinimumWageCheck:
    """시급제: 시급을 최저시급과 바로 비교하고, 월 금액은 주휴시간을 포함한 월 소정근로시간으로 환산해 보여 준다.

    주 40시간 초과분은 소정근로시간이 아니므로 월 환산에는 주 40시간까지만 넣고, 초과분은 안내만 붙인다
    (시급제는 초과 시간도 시간마다 따로 받으므로 시급 비교만으로 위반 여부가 정해진다).
    """
    # LLM 인자는 공개 데모 방문자가 유도할 수 있다: bool·inf·비현실적으로 큰 값은 Decimal 예외로 /chat을 500으로
    # 끝내지 않게 TypeError·ValueError로 돌려 LLM이 다시 묻게 한다 (보안 감사 중간)
    if isinstance(hourly_wage, bool) or not isinstance(hourly_wage, int | float):
        raise TypeError("시급은 숫자여야 합니다.")
    _non_negative(hourly_wage=hourly_wage)
    if not math.isfinite(hourly_wage) or hourly_wage > MAX_HOURLY_WAGE:
        raise ValueError(f"시급은 {MAX_HOURLY_WAGE:,}원 이하로 입력해 주세요.")
    counted = min(float(weekly_hours), float(FULL_TIME_WEEKLY_HOURS))
    hours = monthly_standard_hours(counted)
    monthly = int((Decimal(str(hourly_wage)) * hours).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    minimum_monthly = rates.minimum_hourly_wage * hours
    compliant = hourly_wage >= rates.minimum_hourly_wage
    holiday = "주휴시간 포함 " if counted >= 15 else ""
    notes = [
        (
            f"시급 {math.floor(hourly_wage):,}원을 최저시급 {rates.minimum_hourly_wage:,}원과 바로 비교했습니다. "
            f"월로 환산하면 {holiday}월 {hours}시간 × 시급 = {monthly:,}원입니다."
        )
    ]
    over = weekly_hours - FULL_TIME_WEEKLY_HOURS
    if over > 0:
        small = employees is not None and employees < 5
        premium = "가산 없이 시급대로" if small else "시급의 1.5배(상시 5명 이상)"
        notes.append(f"주 40시간을 넘는 {over:g}시간분은 월 환산에 넣지 않았습니다. 그 시간분은 {premium} 따로 줘야 합니다.")
    return MinimumWageCheck(
        monthly_wage=monthly,
        monthly_hours=hours,
        effective_hourly=round(float(hourly_wage), 2),
        minimum_hourly=rates.minimum_hourly_wage,
        minimum_monthly=minimum_monthly,
        compliant=compliant,
        shortfall_monthly=0 if compliant else max(1, minimum_monthly - monthly),  # 미달인데 0원으로 보이지 않게 (QA)
        counted_weekly_hours=counted,
        notes=notes,
    )


def check_minimum_wage(
    monthly_wage: int | None = None,
    weekly_hours: float = 40,
    employees: int | None = None,
    overtime_paid_separately: bool = False,
    rates: Rates = CURRENT,
    hourly_wage: float | None = None,
) -> MinimumWageCheck:
    """월급 또는 시급이 최저임금 이상인지 확인. monthly_wage에는 최저임금 산입 대상 임금만 넣는다.

    시급(hourly_wage)을 주면 시급을 최저시급과 바로 비교하고 월급은 넣지 않는다 (시급이 있으면 월급보다 우선).
    LLM이 시급을 월급으로 직접 바꾸면 주휴시간을 빼먹어 '부족'으로 잘못 답한 사례가 있어
    (2026-12-21 공개 데모), 월 환산은 이 함수가 주휴시간을 포함한 월 소정근로시간으로 한다.

    주 40시간 초과 근무의 처리:
    - 상시 4명 이하: 근로시간 제한(근로기준법 제50조)과 가산수당(제56조)이 적용되지 않으므로
      약정한 시간 전부를 소정근로시간으로 보고 비교한다.
    - 상시 5명 이상 또는 근로자 수 모름: 사장님이 말하는 월급은 보통 연장근로수당까지 포함한 총액이다.
      그래서 최소 총액 = 최저시급 × (주 40시간 기준 월 시간 + 초과시간 × 1.5 × 365/84)와 비교한다
      (연장근로 50% 가산: 근로기준법 제56조 제1항). 근로자 수를 모르면 이 엄격한 기준을 쓰고 안내를 붙인다.
    - 연장근로수당을 따로 준다고 밝힌 경우(overtime_paid_separately)에만 월급을 주 40시간분 기본급으로 보고
      40시간 기준과 비교한다 (소정근로시간 외 임금은 최저임금에 산입하지 않는다: 최저임금법 제6조 제4항 제1호).
    """
    if weekly_hours <= 0:
        raise ValueError("1주 소정근로시간은 0보다 커야 합니다.")
    if hourly_wage:  # 0·None이면 월급으로 비교
        return _check_minimum_hourly(hourly_wage, weekly_hours, employees, rates)
    if monthly_wage is None:
        # "올해 최저시급 얼마?"처럼 임금 없이 불리면 기준값을 함께 돌려준다. 오류 문구만 주면 클라우드 모델이
        # 최저시급을 9,860원·12,850원 등으로 지어냈다 (2026-12-22 클라우드 평가 3/3 재현)
        counted = min(float(weekly_hours), float(FULL_TIME_WEEKLY_HOURS))
        hours = monthly_standard_hours(counted)
        holiday = "주휴시간 포함 " if counted >= 15 else "주 15시간 미만이라 주휴시간 없이 "  # QA: 15시간 미만 문구
        over = (
            f" 주 40시간을 넘는 {float(weekly_hours) - FULL_TIME_WEEKLY_HOURS:g}시간은 연장근로라 따로 계산합니다."
            if weekly_hours > FULL_TIME_WEEKLY_HOURS else ""
        )
        raise ValueError(
            "비교할 월급이나 시급이 없어 최저임금 기준만 안내합니다. "
            f"{rates.year}년 최저시급은 {rates.minimum_hourly_wage:,}원이고, "
            f"주 {counted:g}시간 기준 월 환산({holiday}{hours}시간)은 "
            f"{rates.minimum_hourly_wage * hours:,}원입니다 ({MinimumWageCheck.legal_basis}).{over} "
            "직원 임금과 비교하려면 월급(monthly_wage)이나 시급(hourly_wage)을 넣어 다시 부른다."
        )
    _non_negative(monthly_wage=monthly_wage)
    notes: list[str] = []
    small = employees is not None and employees < 5
    over = max(0.0, weekly_hours - FULL_TIME_WEEKLY_HOURS)
    if over and not small:
        base_hours = monthly_standard_hours(FULL_TIME_WEEKLY_HOURS)
        counted = float(FULL_TIME_WEEKLY_HOURS)
        if overtime_paid_separately:
            hours = base_hours
            notes.append(
                f"연장근로수당을 따로 준다고 해서, 월급을 주 40시간분 기본급으로 보고 비교했습니다. "
                f"초과 {over:g}시간분 연장근로수당(시급의 1.5배)은 별도로 지급해야 합니다."
            )
        else:
            overtime_month = Decimal(str(over)) * Decimal("1.5") * Decimal(365) / Decimal(84)
            hours = int((Decimal(base_hours) + overtime_month).quantize(Decimal(1), rounding=ROUND_HALF_UP))
            notes.append(
                f"월급을 연장근로수당까지 포함한 총액으로 보고, 주 40시간분({base_hours}시간)에 "
                f"초과 {over:g}시간의 1.5배를 월로 환산해 더한 {hours}시간분과 비교했습니다. "
                "연장근로수당을 따로 준다면 기본급만으로 다시 비교해야 합니다."
            )
        if employees is None:
            notes.append(
                "상시 4명 이하 사업장이면 연장근로 가산이 없어 기준이 달라집니다. 근로자 수를 알려주면 다시 계산합니다."
            )
    else:
        counted = weekly_hours
        hours = monthly_standard_hours(weekly_hours)
    minimum_monthly = rates.minimum_hourly_wage * hours
    effective = monthly_wage / hours if hours else 0.0
    return MinimumWageCheck(
        monthly_wage=monthly_wage,
        monthly_hours=hours,
        effective_hourly=round(effective, 2),
        minimum_hourly=rates.minimum_hourly_wage,
        minimum_monthly=minimum_monthly,
        compliant=monthly_wage >= minimum_monthly,
        shortfall_monthly=max(0, minimum_monthly - monthly_wage),
        counted_weekly_hours=counted,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# 4대보험 (산재보험은 업종별 요율, 사업주 전액 부담이라 선택 입력)
# ---------------------------------------------------------------------------
@dataclass
class InsuranceBreakdown:
    pension: int
    health: int
    long_term_care: int
    employment: int
    industrial_accident: int
    total: int


@dataclass
class SocialInsuranceResult:
    taxable_base: int
    employee: InsuranceBreakdown
    employer: InsuranceBreakdown
    notes: list


def social_insurance(
    monthly_wage: int,
    nontaxable: int = 0,
    company_size: str = "under_150",
    industrial_accident_rate: float = 0.0,
    rates: Rates = CURRENT,
) -> SocialInsuranceResult:
    """월 보수 기준 4대보험료 (근로자·사업주 부담분).

    nontaxable: 비과세 소득(예: 식대 월 20만원 한도)은 보험료 산정에서 제외.
    industrial_accident_rate: 업종별 산재보험료율 (예: 0.0086). 모르면 0으로 두고 안내문 표시.
    """
    if company_size not in EMPLOYMENT_STABILITY_RATES:
        raise ValueError(f"company_size는 {list(EMPLOYMENT_STABILITY_RATES)} 중 하나여야 합니다.")

    base = max(0, monthly_wage - nontaxable)
    pension_base = base
    notes = []
    if rates.pension_base_min is not None:
        pension_base = max(pension_base, rates.pension_base_min)
    if rates.pension_base_max is not None:
        pension_base = min(pension_base, rates.pension_base_max)
    else:
        notes.append("국민연금 기준소득월액 상·하한이 설정되지 않아 미적용 상태입니다.")

    ltc_ratio = Decimal(str(rates.long_term_care_income_rate)) / Decimal(str(rates.health_total_rate))
    employer_emp_rate = Decimal(str(rates.employment_employer_unemployment)) + Decimal(
        str(EMPLOYMENT_STABILITY_RATES[company_size])
    )

    ee_pension = _premium(pension_base, rates.pension_employee)
    er_pension = _premium(pension_base, rates.pension_employer)
    ee_health = _premium(base, rates.health_employee)
    er_health = _premium(base, rates.health_employer)
    ee_ltc = _premium(ee_health, ltc_ratio)
    er_ltc = _premium(er_health, ltc_ratio)
    ee_emp = _premium(base, rates.employment_employee)
    er_emp = _premium(base, employer_emp_rate)
    er_ia = _premium(base, industrial_accident_rate)
    if industrial_accident_rate == 0:
        notes.append("산재보험료는 업종별 요율이 필요해 계산하지 않았습니다 (사업주 전액 부담).")

    employee = InsuranceBreakdown(ee_pension, ee_health, ee_ltc, ee_emp, 0, ee_pension + ee_health + ee_ltc + ee_emp)
    employer = InsuranceBreakdown(er_pension, er_health, er_ltc, er_emp, er_ia, er_pension + er_health + er_ltc + er_emp + er_ia)
    return SocialInsuranceResult(base, employee, employer, notes)


# ---------------------------------------------------------------------------
# 연장·야간·휴일 가산수당 (근로기준법 제56조, 5인 미만 사업장은 제11조로 적용 제외)
# ---------------------------------------------------------------------------
@dataclass
class OvertimePayResult:
    applies_premium: bool
    overtime_pay: int
    night_pay: int
    holiday_pay: int
    total: int
    explanation: str
    legal_basis: str = "근로기준법 제56조, 제11조, 같은 법 시행령 제7조 [별표 1]"


def overtime_pay(
    hourly_wage: float,
    overtime_hours: float = 0,
    night_hours: float = 0,
    holiday_hours: float = 0,
    employees: int = 5,
) -> OvertimePayResult:
    """가산수당 계산.

    - overtime_hours: 연장근로 시간 (1일 8시간·1주 40시간 초과분)
    - night_hours: 야간근로 시간 (22시~06시). 연장과 겹치면 양쪽 모두 입력하면 중복 가산됨.
    - holiday_hours: 휴일근로 시간 (8시간 이내 50%, 초과분 100% 가산)
    - employees: 상시 근로자 수. 5인 미만이면 가산수당 미적용(기본 시급만 지급).
    """
    _non_negative(
        hourly_wage=hourly_wage, overtime_hours=overtime_hours, night_hours=night_hours,
        holiday_hours=holiday_hours, employees=employees,
    )
    premium = employees >= 5
    if premium:
        ot = hourly_wage * overtime_hours * 1.5
        night = hourly_wage * night_hours * 0.5  # 야간은 가산분만 (근로 자체 임금은 기본/연장에 포함)
        within8 = min(holiday_hours, 8)
        over8 = max(holiday_hours - 8, 0)
        hol = hourly_wage * (within8 * 1.5 + over8 * 2.0)
        explanation = "상시 5인 이상 사업장: 연장 1.5배, 야간 가산 0.5배, 휴일 8시간 이내 1.5배·초과 2배."
    else:
        ot = hourly_wage * overtime_hours
        night = 0.0
        hol = hourly_wage * holiday_hours
        explanation = "상시 5인 미만 사업장: 가산수당 규정이 적용되지 않아 일한 시간만큼 기본 시급으로 지급합니다."
    return OvertimePayResult(premium, _won(ot), _won(night), _won(hol), _won(ot + night + hol), explanation)


# ---------------------------------------------------------------------------
# LLM 도구 정의 (OpenAI 호환 function calling 스키마 — Ollama/vLLM 공통)
# ---------------------------------------------------------------------------
TOOL_FUNCTIONS = {
    "weekly_holiday_pay": weekly_holiday_pay,
    "check_minimum_wage": check_minimum_wage,
    "social_insurance": social_insurance,
    "overtime_pay": overtime_pay,
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "weekly_holiday_pay",
            "description": "알바·직원의 주휴수당을 계산한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "hourly_wage": {"type": "number", "description": "시급(원)"},
                    "weekly_hours": {"type": "number", "description": "1주 소정근로시간"},
                    "attended_all_days": {
                        "type": "boolean",
                        "description": "사용자가 결근했다고 말한 경우에만 false. 결근 언급이 없으면 생략한다(개근으로 계산)",
                    },
                },
                "required": ["hourly_wage", "weekly_hours"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_minimum_wage",
            "description": "월급이나 시급이 2026년 최저임금 이상인지 확인한다. 최저 월급이 얼마인지 물을 때도 쓴다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "monthly_wage": {
                        "type": "integer",
                        "description": "사용자가 말한 월급(원). 시급만 말했으면 넣지 않는다(직접 월급으로 바꾸지 말 것)",
                    },
                    "hourly_wage": {
                        "type": "number",
                        "description": "사용자가 말한 시급(원). 시급을 말했으면 이것만 넣는다. 월 환산(주휴시간 포함)은 도구가 한다",
                    },
                    "weekly_hours": {"type": "number", "description": "1주 근로시간, 기본 40"},
                    "employees": {
                        "type": "integer",
                        "description": "상시 근로자 수. 주 40시간을 넘게 일할 때만 쓴다(4명 이하면 모든 시간을, 5명 이상이면 연장 1.5배를 반영해 비교). 모르면 생략하고 묻지 않는다(엄격한 기준으로 계산). 주 40시간 이하면 생략한다",
                    },
                    "overtime_paid_separately": {
                        "type": "boolean",
                        "description": "월급과 별도로 연장근로수당을 따로 준다고 사용자가 밝힌 경우에만 true. 언급이 없으면 생략(월급을 연장수당 포함 총액으로 본다)",
                    },
                },
                "required": [],  # 월급·시급 중 하나 (함수가 확인)
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "social_insurance",
            "description": "월급 기준 4대보험료(근로자·사업주 부담분)를 계산한다. 월급만 알면 바로 호출한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "monthly_wage": {"type": "integer", "description": "월 급여 총액(원)"},
                    "nontaxable": {"type": "integer", "description": "비과세 금액(예: 식대 최대 200000)"},
                    "company_size": {
                        "type": "string",
                        "enum": list(EMPLOYMENT_STABILITY_RATES),
                        "description": "사업장 규모. 모르면 생략한다(기본 under_150). 고용보험 사업주 부담분에만 영향이 있고 국민연금·건강보험·장기요양 요율은 규모와 무관하므로 이것 때문에 되묻지 않는다",
                    },
                    "industrial_accident_rate": {"type": "number", "description": "업종별 산재보험료율(모르면 생략)"},
                },
                "required": ["monthly_wage"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "overtime_pay",
            "description": "연장·야간·휴일근로 수당을 계산한다. 5인 미만 사업장 여부를 반드시 반영한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "hourly_wage": {"type": "number"},
                    "overtime_hours": {"type": "number"},
                    "night_hours": {"type": "number"},
                    "holiday_hours": {"type": "number"},
                    "employees": {"type": "integer", "description": "상시 근로자 수"},
                },
                "required": ["hourly_wage", "employees"],
            },
        },
    },
]

