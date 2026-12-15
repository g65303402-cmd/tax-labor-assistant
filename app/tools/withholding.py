"""월급 원천세와 실수령액 (`net_pay`).

소득세는 근로소득 간이세액표(소득세법 시행령 [별표 2] <개정 2026. 2. 27.>, 2026-03-01 이후 지급분)를
data/tax CSV에서 그대로 찾는다. 산식으로 근사하지 않는다 (표 안에 현행법과 다른 값이 박혀 있어 산식은 수천~수만 원 어긋남).
4대보험은 기존 payroll.social_insurance를 그대로 호출한다.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from functools import lru_cache

from app.tools.payroll import social_insurance
from app.tools.rates import EMPLOYMENT_STABILITY_RATES
from app.tools.tax_rates import (
    BASIS_LABEL,
    CHILD_AGE_RANGE,
    CURRENT,
    MAX_PEOPLE,
    TAX_DATA_DIR,
    TaxRates,
    check_amount,
    floor10,
)

TABLE_MISSING = "간이세액표 데이터가 없습니다 (data/tax/README.md 참고)."
TABLE_MIN = 770_000  # 표 최저 구간 (월급여 77만원 미만은 세액 0)
TABLE_MAX = 10_000_000


class WageTableError(RuntimeError):
    """간이세액표 파일이 없거나 형식이 다를 때."""


@dataclass(frozen=True)
class WageTable:
    brackets: tuple[tuple[int, int, tuple[int, ...]], ...]  # (하한 원, 상한 원, 가족 1~11명 세액)
    top: tuple[int, ...]  # 월급여 정확히 1,000만원 행 (1,000만원 초과 산식의 기준 세액)


@lru_cache(maxsize=4)
def load_wage_table(file_name: str = CURRENT.wage_table_file, expected_rows: int = CURRENT.wage_table_rows) -> WageTable:
    """CSV를 한 번만 읽어 캐시한다. 행·열 수가 다르면 WageTableError."""
    path = TAX_DATA_DIR / file_name
    if not path.exists():
        raise WageTableError(TABLE_MISSING)
    brackets: list[tuple[int, int, tuple[int, ...]]] = []
    top: tuple[int, ...] | None = None
    try:
        with path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                taxes = tuple(int(row[f"fam{i}"]) for i in range(1, 12))
                lo, hi = int(row["min_k"]) * 1000, int(row["max_k"]) * 1000
                if lo == hi == TABLE_MAX:
                    top = taxes
                else:
                    brackets.append((lo, hi, taxes))
    except (KeyError, ValueError, TypeError) as e:
        raise WageTableError("간이세액표 파일이 깨졌습니다 (열 이름이나 숫자 형식). data/tax/README.md대로 다시 만드세요.") from e
    if len(brackets) != expected_rows or top is None:
        raise WageTableError(f"간이세액표 데이터 형식이 다릅니다 (구간 {len(brackets)}개, 예상 {expected_rows}개). data/tax/README.md 참고.")
    return WageTable(tuple(brackets), top)


def _family_tax(taxes: tuple[int, ...], dependents: int) -> int:
    """공제대상가족 수 열에서 세액을 고른다. 12명 이상은 별표 2 비고 4호: 11명 세액 − (10명 − 11명) × 초과 인원."""
    if dependents <= 11:
        return taxes[dependents - 1]
    return max(taxes[10] - (taxes[9] - taxes[10]) * (dependents - 11), 0)


def table_tax(taxable_wage: int, dependents: int, rates: TaxRates = CURRENT) -> tuple[int, bool]:
    """간이세액표 세액 (자녀 차감·비율 적용 전)과 1,000만원 초과 산식을 썼는지 여부."""
    table = load_wage_table(rates.wage_table_file, rates.wage_table_rows)
    if taxable_wage < TABLE_MIN:
        return 0, False
    if taxable_wage < TABLE_MAX:
        for lo, hi, taxes in table.brackets:
            if lo <= taxable_wage < hi:
                return _family_tax(taxes, dependents), False
        raise WageTableError("간이세액표에서 구간을 찾지 못했습니다.")
    base = _family_tax(table.top, dependents)
    if taxable_wage == TABLE_MAX:
        return base, False
    for limit, fixed, start, share, rate in rates.high_wage_brackets:
        if limit is None or taxable_wage <= limit:
            return floor10(base + fixed + (Decimal(taxable_wage - start) * share * rate)), True
    raise WageTableError("1,000만원 초과 산식 구간을 찾지 못했습니다.")  # 마지막 구간 상한이 None이라 오지 않는다


def child_deduction(children: int, rates: TaxRates = CURRENT) -> int:
    """자녀 차감액 (2026-03-01 이후): 1명 20,830원, 2명 45,830원, 3명 이상 2명 초과 1명당 33,330원 추가."""
    if children <= 0:
        return 0
    if children == 1:
        return rates.child_deduction_1
    return rates.child_deduction_2 + rates.child_deduction_extra * (children - 2)


@dataclass
class NetPayResult:
    basis_label: str
    table_effective_from: str
    monthly_wage: int
    taxable_wage: int
    insurance_employee: dict
    table_tax: int
    child_deduction: int
    income_tax: int
    local_income_tax: int
    total_deduction: int
    net_pay: int
    employer_insurance_total: int
    explanation: str
    notes: list[str] = field(default_factory=list)
    legal_basis: str = "소득세법 제129조, 제134조, 같은 법 시행령 제189조, 제194조 [별표 2], 지방세법 제103조의13"


def net_pay(
    monthly_wage: int,
    nontaxable: int = 0,
    dependents: int | None = None,
    children: int = 0,
    withholding_ratio: int = 100,
    company_size: str = "under_150",
    rates: TaxRates = CURRENT,
) -> NetPayResult:
    """월급에서 4대보험 근로자분·근로소득세(간이세액표)·지방소득세를 뺀 실수령액."""
    check_amount("monthly_wage", monthly_wage)
    check_amount("nontaxable", nontaxable)
    if nontaxable > monthly_wage:
        raise ValueError("nontaxable(비과세 금액)은 월급보다 클 수 없습니다.")
    told_dependents = dependents is not None
    dependents = 1 if dependents is None else dependents
    if isinstance(dependents, bool) or not isinstance(dependents, int) or not 1 <= dependents <= MAX_PEOPLE:
        raise ValueError(f"dependents(공제대상가족 수, 본인 포함)는 1~{MAX_PEOPLE} 사이의 정수여야 합니다.")
    if isinstance(children, bool) or not isinstance(children, int) or not 0 <= children <= MAX_PEOPLE:
        raise ValueError(f"children(자녀 수)는 0~{MAX_PEOPLE} 사이의 정수여야 합니다.")
    if children > dependents - 1:
        raise ValueError("자녀 수는 본인을 뺀 공제대상가족 수보다 많을 수 없습니다 (자녀도 공제대상가족에 포함).")
    if isinstance(withholding_ratio, bool) or not isinstance(withholding_ratio, int) or withholding_ratio not in (80, 100, 120):
        raise ValueError("withholding_ratio는 80, 100, 120 중 하나여야 합니다.")

    taxable = monthly_wage - nontaxable
    base_tax, high_formula = table_tax(taxable, dependents, rates)
    deduct = min(child_deduction(children, rates), base_tax)
    # 순서 [확인 필요]: (표 세액 − 자녀 차감, 최소 0) × 비율 → 10원 미만 버림 → 1,000원 미만이면 0원
    income_tax = floor10(Decimal(base_tax - deduct) * withholding_ratio / 100)
    if income_tax < 1000:
        income_tax = 0
    local_tax = floor10(Decimal(income_tax) * rates.local_tax_rate)

    insurance = social_insurance(monthly_wage, nontaxable, company_size)
    employee = asdict(insurance.employee)
    total_deduction = employee["total"] + income_tax + local_tax

    notes: list[str] = []
    if not told_dependents:
        notes.append("공제대상가족 수를 알려주지 않아 본인 1명 기준으로 계산했습니다.")
    if taxable < TABLE_MIN:
        notes.append("과세 월급여가 77만원 미만이라 간이세액표상 소득세가 없습니다.")
    if high_formula:
        notes.append("월급여 1,000만원 초과분은 별표 2 산식으로 계산했고, 끝수 처리는 별표에 없어 10원 미만 버림으로 했습니다.")
    if withholding_ratio != 100:
        notes.append("80%·120% 비율과 자녀 차감을 적용하는 순서는 공식 확인 전이라 (표 세액 − 자녀 차감) × 비율로 계산했습니다.")
    lo, hi = CHILD_AGE_RANGE
    if children:
        notes.append(f"자녀 차감은 간이세액표 기준 {lo}세 이상 {hi}세 이하 자녀에 적용합니다.")
    notes.append(f"매달 떼는 소득세는 간이세액표({rates.wage_table_effective_from} 이후 지급분) 기준 예상치이며 연말정산 때 실제 세액으로 정산됩니다.")
    explanation = (
        f"실수령액 = 월급 {monthly_wage:,}원 − 4대보험 {employee['total']:,}원 − 소득세 {income_tax:,}원 − 지방소득세 {local_tax:,}원 "
        f"= {monthly_wage - total_deduction:,}원 (공제대상가족 {dependents}명, 자녀 {children}명, 간이세액표 {withholding_ratio}% 기준)."
    )
    return NetPayResult(
        BASIS_LABEL, rates.wage_table_effective_from, monthly_wage, taxable, employee, base_tax, deduct,
        income_tax, local_tax, total_deduction, monthly_wage - total_deduction, insurance.employer.total,
        explanation, notes,
    )


TOOL_FUNCTIONS = {"net_pay": net_pay}

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "net_pay",
        "description": "직원 월급에서 4대보험·근로소득세·지방소득세를 뺀 실수령액을 계산한다. '실수령액', '세금 떼고', '원천세' 질문에 쓴다. 4대보험만 물으면 social_insurance를 쓴다.",
        "parameters": {
            "type": "object",
            "properties": {
                "monthly_wage": {"type": "integer", "description": "월 급여 총액(원, 비과세 포함)"},
                "nontaxable": {"type": "integer", "description": "비과세 금액(원, 식대 월 20만원 등). 말한 경우만"},
                "dependents": {"type": "integer", "description": "공제대상가족 수, 본인 포함(배우자·자녀도 1명씩). 말한 경우만"},
                "children": {"type": "integer", "description": f"{CHILD_AGE_RANGE[0]}세 이상 {CHILD_AGE_RANGE[1]}세 이하 자녀 수. 말한 경우만"},
                "withholding_ratio": {"type": "integer", "enum": [80, 100, 120], "description": "근로자가 선택한 원천징수 비율 (기본 100)"},
                "company_size": {"type": "string", "enum": list(EMPLOYMENT_STABILITY_RATES), "description": "회사 규모 (사업주 고용보험 부담분에만 영향, 기본 under_150)"},
            },
            "required": ["monthly_wage"],
        },
    },
}
