"""사업자 세무 도구: 프리랜서 3.3% 원천징수, 부가가치세 예상 납부액, 종합소득세 대략 계산.

기준값은 app/tools/tax_rates.py (2026년 기준). 금액 계산은 Decimal, 끝수는 명세의 규칙만 적용한다.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.tools.tax_calendar import holiday_gap_note, shift_deadline
from app.tools.tax_rates import (
    BASIS_LABEL,
    CURRENT,
    ESTIMATE_NOTE,
    FREELANCER_RATE_VALID_UNTIL,
    INDUSTRY_LABELS,
    MAX_PEOPLE,
    TaxRates,
    check_amount,
    floor10,
    floor_won,
)

# ---------------------------------------------------------------------------
# 프리랜서 사업소득 원천징수
# ---------------------------------------------------------------------------

# 근로자성 판단 요소 (대법원 2006. 12. 7. 선고 2004다29736). 제품 휴리스틱이며 법적 판정이 아니다.
WORKER_SIGNALS = {
    "fixed_schedule": "출퇴근 시간·근무 장소 지정",
    "directed_work": "업무 지시·감독",
    "fixed_pay": "고정 보수",
    "exclusive": "전속성 (사실상 이 가게 일만 함)",
    "uses_employer_tools": "사장님이 도구·비품 제공",
}
WORKER_RISK_MESSAGE = (
    "근로자로 인정되면 주휴·가산수당·연차·퇴직금·최저임금과 4대보험 소급 가입 책임이 생길 수 있습니다. "
    "법적 판정이 아니며, 계약서 형식이 아니라 실제 일하는 방식으로 판단합니다(대법원 2004다29736)."
)
RATE_2027_WARNING = (
    "2027년 1월 1일 이후 지급분부터 인적용역 사업소득 원천징수세율이 3%에서 2%(지방소득세 포함 2.2%)로 낮아진다고 "
    "보도되었습니다(2026.12.2. 국회 통과). 공포된 법률을 확인하기 전이라 계산하지 않았습니다. "
    "보험모집·방문판매·음료품배달은 3%가 유지됩니다."
)


@dataclass
class WorkerRisk:
    level: str  # unknown / low / medium / high
    matched: list[str]
    message: str


@dataclass
class FreelancerWithholdingResult:
    basis_label: str
    payment: int
    pay_date: str
    rate_status: str  # current / changed_2027
    income_tax: int | None
    local_income_tax: int | None
    total_withholding: int | None
    net_payment: int | None
    filing_deadline: str
    worker_risk: WorkerRisk
    warnings: list[str] = field(default_factory=list)
    explanation: str = ""
    notes: list[str] = field(default_factory=list)
    legal_basis: str = "소득세법 제127조, 제128조, 제129조 제1항 제3호, 지방세법 제103조의13"


def _parse_date(name: str, value: object) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{name}은(는) YYYY-MM-DD 형식이어야 합니다.")  # noqa: TRY004 (run_tool이 ValueError를 인자 오류로 안내)
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"{name}은(는) YYYY-MM-DD 형식이어야 합니다.") from e


def _worker_risk(signals: dict[str, bool | None]) -> WorkerRisk:
    for name, value in signals.items():
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{name}은(는) true 또는 false여야 합니다.")
    told = {k: v for k, v in signals.items() if v is not None}
    matched = [WORKER_SIGNALS[k] for k, v in told.items() if v]
    if not told:
        level = "unknown"
    elif not matched:
        level = "low"
    elif len(matched) <= 2:
        level = "medium"
    else:
        level = "high"
    return WorkerRisk(level, matched, WORKER_RISK_MESSAGE)


def freelancer_withholding(
    payment: int,
    pay_date: str | None = None,
    fixed_schedule: bool | None = None,
    directed_work: bool | None = None,
    fixed_pay: bool | None = None,
    exclusive: bool | None = None,
    uses_employer_tools: bool | None = None,
    rates: TaxRates = CURRENT,
    today: date | None = None,
) -> FreelancerWithholdingResult:
    """프리랜서 보수의 원천징수(소득세 3% + 지방소득세 10%)와 실지급액. 2027년 지급분은 세율 변경 경고만 한다."""
    check_amount("payment", payment)
    paid = _parse_date("pay_date", pay_date) if pay_date is not None else (today or date.today())
    risk = _worker_risk({
        "fixed_schedule": fixed_schedule, "directed_work": directed_work, "fixed_pay": fixed_pay,
        "exclusive": exclusive, "uses_employer_tools": uses_employer_tools,
    })
    # 원천세 신고·납부: 지급한 달의 다음 달 10일 (소득세법 제128조 ①)
    ny, nm = (paid.year + 1, 1) if paid.month == 12 else (paid.year, paid.month + 1)
    deadline = shift_deadline(date(ny, nm, 10)).isoformat()
    # 사업소득 간이지급명세서: 지급한 달의 다음 달 말일 (소득세법 제164조의3)
    statement_due = shift_deadline(date(ny, nm, calendar.monthrange(ny, nm)[1])).isoformat()
    due_text = f"원천세 신고·납부 기한 {deadline}(지급한 달의 다음 달 10일), 간이지급명세서 제출 기한 {statement_due}(다음 달 말일)."
    notes = [ESTIMATE_NOTE]
    if gap := holiday_gap_note(date(ny, nm, 10), date(ny, nm, calendar.monthrange(ny, nm)[1])):
        notes.append(gap)
    if pay_date is None:
        notes.insert(0, f"지급일을 몰라 오늘({paid.isoformat()}) 지급 기준으로 계산했습니다.")

    if paid > FREELANCER_RATE_VALID_UNTIL:
        return FreelancerWithholdingResult(
            BASIS_LABEL, payment, paid.isoformat(), "changed_2027", None, None, None, None, deadline, risk,
            warnings=[RATE_2027_WARNING],
            explanation=(
                f"{paid.year}년 지급분은 원천징수세율이 2.2%(소득세 2% + 지방소득세 0.2%)로 낮아질 예정이라 "
                f"계산하지 않았습니다(공포된 법률 확인 전). "
                "2026년까지 쓰던 세율로 계산한 금액은 이 지급분에 맞지 않습니다. "
                f"{due_text}"
            ),
            notes=notes,
        )

    income_tax = floor10(Decimal(payment) * rates.freelancer_rate)
    local_tax = floor10(Decimal(income_tax) * rates.local_tax_rate)
    total = income_tax + local_tax
    if paid.year == FREELANCER_RATE_VALID_UNTIL.year:
        notes.insert(0, "2027년 1월 1일 이후 지급분부터 세율이 2%(지방소득세 포함 2.2%)로 바뀝니다(국회 통과 보도, 공포 확인 전). "
                        "12월에 한 일이라도 1월에 지급하면 새 세율 대상입니다.")
    return FreelancerWithholdingResult(
        BASIS_LABEL, payment, paid.isoformat(), "current", income_tax, local_tax, total, payment - total, deadline, risk,
        explanation=(
            f"원천징수 = 소득세 {payment:,}원 × 3% = {income_tax:,}원 + 지방소득세 {local_tax:,}원 = {total:,}원, "
            f"실지급액 {payment - total:,}원. {due_text}"
        ),
        notes=notes,
    )


# ---------------------------------------------------------------------------
# 부가가치세
# ---------------------------------------------------------------------------


@dataclass
class VatResult:
    basis_label: str
    taxpayer_type: str
    period: str
    output_tax: int
    input_tax: int
    payable: int
    refund: bool
    refund_amount: int
    exempt: bool
    filing_deadline: str
    explanation: str
    notes: list[str] = field(default_factory=list)
    legal_basis: str = ""


def _vat_period(taxpayer_type: str, period: str | None, today: date) -> tuple[str, date]:
    """(표시용 과세기간, 신고 기한 법정일). 일반 'YYYY-1'/'YYYY-2', 간이 'YYYY'."""
    if taxpayer_type == "general":
        if period is None:
            period = f"{today.year}-{1 if today.month <= 6 else 2}"
        message = "일반과세자 period는 'YYYY-1' 또는 'YYYY-2' 형식이어야 합니다."
        if not isinstance(period, str):
            raise ValueError(message)  # 숫자·목록이 오면 split에서 AttributeError가 나 500으로 샌다 (보안 감사)
        try:
            year_s, half_s = period.split("-")
            year, half = int(year_s), int(half_s)
        except ValueError as e:
            raise ValueError(message) from e
        if half not in (1, 2) or not 1 <= year <= 9998:
            raise ValueError(message)
        if half == 1:
            return f"{year}년 1기 (1월 1일~6월 30일)", date(year, 7, 25)
        return f"{year}년 2기 (7월 1일~12월 31일)", date(year + 1, 1, 25)
    if period is None:
        period = str(today.year)
    if not (isinstance(period, str) and period.isdigit() and len(period) == 4):
        raise ValueError("간이과세자 period는 'YYYY' 형식이어야 합니다.")
    year = int(period)
    return f"{year}년 (1월 1일~12월 31일)", date(year + 1, 1, 25)


def _supply_value(amount: int, include_vat: bool) -> int:
    """부가세 포함 금액을 공급가액으로 (× 100/110, 원 미만 버림)."""
    return floor_won(Decimal(amount) * 100 / 110) if include_vat else amount


def vat_estimate(
    taxpayer_type: str,
    sales: int,
    sales_include_vat: bool | None = None,
    purchases_with_invoice: int = 0,
    purchases_include_vat: bool = True,
    industry: str | None = None,
    period: str | None = None,
    rates: TaxRates = CURRENT,
    today: date | None = None,
) -> VatResult:
    """한 과세기간의 부가가치세 예상 납부액과 신고 기한 (일반·간이과세자)."""
    if taxpayer_type not in ("general", "simplified"):
        raise ValueError("taxpayer_type은 general(일반과세자) 또는 simplified(간이과세자)여야 합니다.")
    check_amount("sales", sales)
    check_amount("purchases_with_invoice", purchases_with_invoice)
    for name, value in (("sales_include_vat", sales_include_vat), ("purchases_include_vat", purchases_include_vat)):
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{name}은(는) true 또는 false여야 합니다.")
    label, legal_due = _vat_period(taxpayer_type, period, today or date.today())
    deadline = shift_deadline(legal_due).isoformat()
    notes: list[str] = [gap] if (gap := holiday_gap_note(legal_due)) else []

    if taxpayer_type == "general":
        include = bool(sales_include_vat)  # 일반과세자 기본: 공급가액
        sales_value = _supply_value(sales, include)
        purchase_value = _supply_value(purchases_with_invoice, purchases_include_vat)
        output_tax = floor_won(Decimal(sales_value) * rates.vat_rate)
        input_tax = floor_won(Decimal(purchase_value) * rates.vat_rate)
        diff = output_tax - input_tax
        if include or purchases_include_vat and purchases_with_invoice:
            notes.append("부가세 포함 금액은 × 100/110으로 공급가액을 구했습니다(원 미만 버림).")
        notes += ["개인 일반과세자는 4월·10월 예정고지로 이미 낸 세액을 빼고 냅니다(이 계산에는 반영하지 않음).",
                  "신용카드 매출 세액공제·전자신고 세액공제는 반영하지 않았습니다.", ESTIMATE_NOTE]
        payable, refund_amount = max(diff, 0), max(-diff, 0)
        explanation = (
            f"매출세액 {sales_value:,}원 × 10% = {output_tax:,}원 − 매입세액 {purchase_value:,}원 × 10% = {input_tax:,}원 → "
            + (f"납부 예상 {payable:,}원." if diff >= 0 else f"환급 예상 {refund_amount:,}원.")
        )
        return VatResult(BASIS_LABEL, "general", label, output_tax, input_tax, payable, diff < 0, refund_amount, False,
                         deadline, explanation, notes, "부가가치세법 제30조, 제37조, 제38조, 제49조")

    # 간이과세자: 공급대가(부가세 포함) × 업종별 부가가치율 × 10% − 매입 공급대가 × 0.5%
    if industry not in rates.value_added_ratios:
        raise ValueError(f"간이과세자는 industry가 필요합니다: {list(rates.value_added_ratios)} 중 하나.")
    if sales_include_vat is False:
        raise ValueError("간이과세자 매출은 부가세를 포함한 공급대가로 입력합니다.")
    ratio = rates.value_added_ratios[industry]
    output_tax = floor_won(Decimal(sales) * ratio * rates.vat_rate)
    input_tax = floor_won(Decimal(purchases_with_invoice) * rates.simplified_input_credit_rate)
    exempt = sales < rates.simplified_exempt_below
    payable = 0 if exempt else max(output_tax - input_tax, 0)  # 공제가 커도 환급은 없다 (제63조 ⑥)
    if exempt:
        notes.append(f"공급대가 {rates.simplified_exempt_below:,}원 미만이라 납부 의무가 면제됩니다. 신고는 해야 합니다.")
    if sales >= rates.simplified_threshold:
        notes.append(f"직전 연도 공급대가가 {rates.simplified_threshold:,}원 이상이면 일반과세자 대상입니다.")
    notes += ["올해 중간에 개업했다면 12개월로 환산해 면제 여부를 판단합니다(이 계산에는 반영하지 않음).", ESTIMATE_NOTE]
    explanation = (
        f"공급대가 {sales:,}원 × 부가가치율 {int(ratio * 100)}% ({INDUSTRY_LABELS[industry]}) × 10% = {output_tax:,}원 − "
        f"매입 공제 {purchases_with_invoice:,}원 × 0.5% = {input_tax:,}원 → "
        + ("납부 면제." if exempt else f"납부 예상 {payable:,}원.")
    )
    return VatResult(BASIS_LABEL, "simplified", label, output_tax, input_tax, payable, False, 0, exempt,
                     deadline, explanation, notes, "부가가치세법 제61조, 제63조, 제67조, 제69조, 같은 법 시행령 제111조")


# ---------------------------------------------------------------------------
# 종합소득세 (사업소득 대략 계산)
# ---------------------------------------------------------------------------


@dataclass
class IncomeTaxResult:
    basis_label: str
    business_income: int
    taxable_income: int
    bracket_rate: str
    calculated_tax: int
    local_income_tax: int
    prepaid_tax: int
    additional_payment: int
    refund_expected: int
    filing_deadline: str
    explanation: str
    notes: list[str] = field(default_factory=list)
    legal_basis: str = "소득세법 제50조, 제55조, 제70조, 지방세법 제92조"


def income_tax_estimate(
    revenue: int,
    expenses: int,
    dependents: int = 1,
    other_deductions: int = 0,
    prepaid_tax: int = 0,
    rates: TaxRates = CURRENT,
) -> IncomeTaxResult:
    """사업소득으로 종합소득세·지방소득세를 대략 계산하고, 이미 낸 세액을 빼 추가 납부·환급 예상액을 낸다."""
    for name, value in (("revenue", revenue), ("expenses", expenses), ("other_deductions", other_deductions), ("prepaid_tax", prepaid_tax)):
        check_amount(name, value)
    if isinstance(dependents, bool) or not isinstance(dependents, int) or not 1 <= dependents <= MAX_PEOPLE:
        raise ValueError(f"dependents(본인 포함 공제 인원)는 1~{MAX_PEOPLE} 사이의 정수여야 합니다.")
    business_income = revenue - expenses
    notes = ["세액공제·감면·추가공제를 반영하지 않은 대략치입니다.", ESTIMATE_NOTE,
             "성실신고확인 대상 사업자는 6월 30일까지 신고합니다."]
    if business_income < 0:
        notes.insert(0, f"경비가 수입보다 많아 결손금 {-business_income:,}원이 생깁니다. 결손금은 다른 소득에서 빼거나 다음 해로 넘길 수 있습니다.")
    deduction = rates.basic_deduction * dependents + other_deductions
    taxable = max(business_income - deduction, 0)
    rate, progressive = rates.income_tax_brackets[-1][1:]
    for limit, r, p in rates.income_tax_brackets:
        if limit is None or taxable <= limit:
            rate, progressive = r, p
            break
    calculated = max(floor_won(Decimal(taxable) * rate) - progressive, 0) if taxable else 0
    local = floor_won(Decimal(calculated) * rates.local_tax_rate)
    diff = calculated - prepaid_tax
    year = rates.year
    deadline = shift_deadline(date(year + 1, 5, 31)).isoformat()
    explanation = (
        f"소득금액 {max(business_income, 0):,}원(수입 {revenue:,} − 경비 {expenses:,}) − 공제 {deduction:,}원 = 과세표준 {taxable:,}원 → "
        f"산출세액 {taxable:,} × {int(rate * 100)}% − 누진공제 {progressive:,} = {calculated:,}원, 지방소득세 {local:,}원. "
        + (f"이미 낸 {prepaid_tax:,}원을 빼면 추가 납부 {diff:,}원." if diff >= 0 else f"이미 낸 {prepaid_tax:,}원이 더 많아 환급 예상 {-diff:,}원.")
    )
    return IncomeTaxResult(
        BASIS_LABEL, business_income, taxable, f"{int(rate * 100)}%", calculated, local, prepaid_tax,
        max(diff, 0), max(-diff, 0), deadline, explanation, notes,
    )


# ---------------------------------------------------------------------------
# 도구 등록 정보
# ---------------------------------------------------------------------------

TOOL_FUNCTIONS = {
    "freelancer_withholding": freelancer_withholding,
    "vat_estimate": vat_estimate,
    "income_tax_estimate": income_tax_estimate,
}

_WORKER_PROPS = {
    "fixed_schedule": {"type": "boolean", "description": "출퇴근 시간·근무 장소를 사장님이 정하는지 (말한 경우만)"},
    "directed_work": {"type": "boolean", "description": "업무 내용·방법을 사장님이 지시·감독하는지 (말한 경우만)"},
    "fixed_pay": {"type": "boolean", "description": "성과와 상관없이 시간·월 단위 고정 보수인지 (말한 경우만)"},
    "exclusive": {"type": "boolean", "description": "사실상 이 가게 일만 하는지 (말한 경우만)"},
    "uses_employer_tools": {"type": "boolean", "description": "도구·비품을 사장님이 주는지 (말한 경우만)"},
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "freelancer_withholding",
            "description": "프리랜서(사업소득)에게 보수를 줄 때 떼는 원천징수 3.3%와 실지급액을 계산하고, 직원처럼 일하면 근로자로 볼 위험을 안내한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "payment": {"type": "integer", "description": "원천징수 전 지급액(원)"},
                    "pay_date": {"type": "string", "description": "지급일 YYYY-MM-DD. 사용자가 말한 경우에만"},
                    **_WORKER_PROPS,
                },
                "required": ["payment"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "vat_estimate",
            "description": "한 과세기간의 부가가치세 예상 납부액과 신고 기한을 계산한다. 일반과세자·간이과세자를 구분한다. 과세 유형이나 매출을 모르면 먼저 묻는다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "taxpayer_type": {"type": "string", "enum": ["general", "simplified"], "description": "general=일반과세자, simplified=간이과세자"},
                    "sales": {"type": "integer", "description": "과세기간 매출(원). 간이과세자는 부가세 포함 금액"},
                    "sales_include_vat": {"type": "boolean", "description": "일반과세자 매출이 부가세 포함 금액이면 true"},
                    "purchases_with_invoice": {"type": "integer", "description": "세금계산서·카드 등 증빙 있는 매입액(원)"},
                    "purchases_include_vat": {"type": "boolean", "description": "매입액이 부가세 포함이면 true (기본 true)"},
                    "industry": {"type": "string", "enum": list(CURRENT.value_added_ratios), "description": "간이과세자 업종: retail_food=소매·음식점, manufacturing=제조, lodging=숙박, construction_transport_it_service=건설·운수·IT·기타 서비스, finance_professional_realestate=금융·전문서비스·부동산"},
                    "period": {"type": "string", "description": "일반 'YYYY-1'/'YYYY-2', 간이 'YYYY'. 말하지 않으면 넣지 않는다"},
                },
                "required": ["taxpayer_type", "sales"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "income_tax_estimate",
            "description": "연 사업 수입과 경비로 종합소득세·지방소득세를 대략 계산하고, 이미 뗀 세액을 빼 추가 납부·환급 예상액을 알려준다. 수입이나 경비를 모르면 먼저 묻는다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "revenue": {"type": "integer", "description": "연 사업 수입(원)"},
                    "expenses": {"type": "integer", "description": "연 필요경비(원)"},
                    "dependents": {"type": "integer", "description": "기본공제 인원, 본인 포함 (기본 1)"},
                    "other_deductions": {"type": "integer", "description": "국민연금 등 그 밖의 소득공제 합계(원)"},
                    "prepaid_tax": {"type": "integer", "description": "이미 낸 소득세: 3% 원천징수·중간예납(원)"},
                },
                "required": ["revenue", "expenses"],
            },
        },
    },
]
