"""월별 급여대장 계산·확정 (2단계, docs/specs/2026-12-17-employee-store.md "급여 계산 규칙").

- 계산은 1단계 도구(net_pay, freelancer_withholding)를 그대로 부른다. 같은 입력이면 도구를 직접 부른 값과 같다.
- 도구 호출은 저장소 트랜잭션 밖에서 하고, 그 달 draft 교체만 한 트랜잭션으로 한다.
- 확정한 달은 다시 계산하지 않고 저장값만 읽는다 (D9). 확정 취소는 없다.
- 로그·오류 문구에 이름·금액을 넣지 않는다. 이 모듈은 LLM·관측 모듈을 불러오지 않는다.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
from datetime import date

from app.store import ConflictError, NotFoundError, StoreError, now_kst
from app.tools.business_tax import freelancer_withholding
from app.tools.payroll import check_minimum_wage, monthly_standard_hours
from app.tools.rates import CURRENT as LABOR_RATES
from app.tools.tax_rates import CURRENT as TAX_RATES
from app.tools.withholding import WageTableError, net_pay

log = logging.getLogger(__name__)

FIRST_MONTH, LAST_MONTH = "2026-03", "2026-12"  # 간이세액표 적용(2026-03) ~ D4(2026년만)
_YM = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
MONTH_RANGE_MESSAGE = "2026년 3월~12월 급여만 계산합니다 (월은 YYYY-MM 형식)."
STALE_MESSAGE = "계산 뒤에 직원 정보가 바뀌었습니다. 다시 계산하세요."
PRORATE_NOTE = "{}입니다. 일할 계산을 하지 않고 월 전액으로 계산했습니다. 실제 지급액에 맞게 직접 확인하세요."
NO_INSURANCE_NOTE = "4대보험 미가입으로 보험료를 계산하지 않았습니다."
# 급여 결과를 바꾸는 직원 값 (계산 뒤 이 값이 바뀌면 확정을 막는다)
BASIS_FIELDS = (
    "employment_type", "hire_date", "termination_date", "wage_type", "wage_amount", "weekly_hours",
    "social_insurance", "dependents", "children", "nontaxable", "pay_day",
)
TOTAL_FIELDS = ("gross_pay", "insurance_employee", "income_tax", "local_income_tax", "net_pay", "employer_insurance")


class BusinessRuleError(StoreError):
    """업무 규칙 위반 (API에서 400)."""


def parse_month(year_month: str) -> tuple[int, int]:
    m = _YM.match(year_month or "")
    if not m or not FIRST_MONTH <= year_month <= LAST_MONTH:
        raise BusinessRuleError(MONTH_RANGE_MESSAGE)
    return int(m.group(1)), int(m.group(2))


def _in_month(employee: dict, first: str, last: str) -> str | None:
    """그 달에 재직 중이면 None, 아니면 제외 사유."""
    if employee["hire_date"] > last:
        return "입사 전"
    if employee["termination_date"] and employee["termination_date"] < first:
        return "퇴사 후"
    return None


def _business_basis(business: dict | None) -> dict:
    business = business or {}
    return {"company_size": business.get("company_size") or "under_150", "employee_count": business.get("employee_count")}


def _month_fingerprint(employees: list[dict], business: dict | None, first: str, last: str) -> str:
    """그 달 대상 직원 전체와 사업장 기준의 지문. 계산 때와 확정 때가 다르면 stale."""
    targets = [{k: e[k] for k in ("id", *BASIS_FIELDS)} for e in employees if _in_month(e, first, last) is None]
    raw = json.dumps({"business": _business_basis(business), "targets": targets}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _row_for(employee: dict, business: dict | None, year: int, month: int, first: str, last: str) -> dict:
    """직원 한 명의 급여 행. 도구 검증 오류는 ValueError/WageTableError로 올린다."""
    biz = _business_basis(business)
    notes: list[str] = []
    for label, day in (("입사월", employee["hire_date"]), ("퇴사월", employee["termination_date"])):
        if day and first <= day <= last:
            notes.append(PRORATE_NOTE.format(label))

    if employee["employment_type"] == "freelancer":
        last_day = calendar.monthrange(year, month)[1]
        pay_date = date(year, month, min(employee["pay_day"] or last_day, last_day)).isoformat()
        r = freelancer_withholding(payment=employee["wage_amount"], pay_date=pay_date)
        if r.rate_status != "current" or r.income_tax is None:
            raise ValueError("freelancer rate not supported")
        amounts = {
            "gross_pay": employee["wage_amount"], "nontaxable": 0, "insurance_employee": 0,
            "income_tax": r.income_tax, "local_income_tax": r.local_income_tax,
            "total_deduction": r.total_withholding, "net_pay": r.net_payment, "employer_insurance": 0,
        }
        insurance: dict = {}
        notes = [*r.notes, *notes]
    else:
        if employee["wage_type"] == "hourly":
            gross, nontaxable = employee["wage_amount"] * monthly_standard_hours(employee["weekly_hours"]), 0
        else:
            gross, nontaxable = employee["wage_amount"], employee["nontaxable"]
        r = net_pay(
            monthly_wage=gross, nontaxable=nontaxable, dependents=employee["dependents"],
            children=employee["children"], company_size=biz["company_size"],
        )
        insurance = {k: v for k, v in r.insurance_employee.items() if k != "total"}
        amounts = {
            "gross_pay": gross, "nontaxable": nontaxable, "insurance_employee": r.insurance_employee["total"],
            "income_tax": r.income_tax, "local_income_tax": r.local_income_tax,
            "total_deduction": r.total_deduction, "net_pay": r.net_pay, "employer_insurance": r.employer_insurance_total,
        }
        notes = [*r.notes, *notes]
        if not employee["social_insurance"]:
            # 간이세액표 세액은 보험료와 무관하므로 소득세는 그대로 두고 보험료만 0으로 다시 합산한다
            insurance = {k: 0 for k in insurance}
            deduction = r.income_tax + r.local_income_tax
            amounts.update(insurance_employee=0, employer_insurance=0, total_deduction=deduction, net_pay=gross - deduction)
            notes.append(NO_INSURANCE_NOTE)
        if employee["weekly_hours"]:
            check = check_minimum_wage(
                monthly_wage=gross, weekly_hours=employee["weekly_hours"], employees=biz["employee_count"],
            )
            if not check.compliant:
                notes.append(
                    f"최저임금({LABOR_RATES.minimum_hourly_wage:,}원/시간)에 못 미칠 수 있습니다. 노무 상담에서 확인하세요."
                )

    return {
        "employee_id": employee["id"], **amounts, "tax_year": TAX_RATES.year,
        "table_effective_from": TAX_RATES.wage_table_effective_from,
        "basis": {"employee": {k: employee[k] for k in BASIS_FIELDS}, **biz},
        "insurance": insurance, "notes": notes,
    }


def _present(year_month: str, status: str, rows: list[dict], employees: list[dict], skipped: list[dict] | None = None) -> dict:
    """API 응답 모양. 직원 이름은 항상 현재 직원 목록에서 채운다."""
    names = {e["id"]: (e["name"], e["employment_type"]) for e in employees}
    out_rows = []
    for r in rows:
        name, kind = names.get(r["employee_id"], (None, None))
        out_rows.append({
            "employee_id": r["employee_id"], "employee_name": name, "employment_type": kind,
            **{k: r[k] for k in ("gross_pay", "nontaxable", "insurance_employee", "income_tax", "local_income_tax",
                                 "total_deduction", "net_pay", "employer_insurance")},
            "insurance_detail": r["insurance"], "notes": r["notes"], "status": r["status"],
            "tax_year": r["tax_year"], "table_effective_from": r["table_effective_from"],
            "finalized_at": r["finalized_at"],
        })
    totals = None
    if rows:
        totals = {k: sum(r[k] for r in rows) for k in TOTAL_FIELDS}
        totals["labor_cost"] = totals["gross_pay"] + totals["employer_insurance"]
    body = {
        "year_month": year_month, "status": status,
        "tax_year": rows[0]["tax_year"] if rows else None,
        "basis_label": f"{rows[0]['tax_year']}년 기준" if rows else None,
        "table_effective_from": rows[0]["table_effective_from"] if rows else None,
        "rows": out_rows, "totals": totals,
    }
    if skipped is not None:
        body["skipped"] = skipped
    return body


def _month_bounds(year: int, month: int) -> tuple[str, str]:
    return date(year, month, 1).isoformat(), date(year, month, calendar.monthrange(year, month)[1]).isoformat()


def calculate_month(store, year_month: str) -> dict:
    """그 달 급여를 계산해 draft로 저장한다. 확정된 달은 ConflictError (D9)."""
    year, month = parse_month(year_month)
    if store.month_status(year_month) == "finalized":
        raise ConflictError(
            f"{year_month}은 이미 확정되어 다시 계산하지 않습니다. 저장된 값은 GET /payroll/{year_month}에서 확인하세요."
        )
    employees = store.list_employees()
    if not employees:
        raise BusinessRuleError("등록된 직원이 없습니다. 직원을 먼저 등록하세요.")
    business = store.get_business()
    first, last = _month_bounds(year, month)
    fingerprint = _month_fingerprint(employees, business, first, last)
    now = now_kst()
    rows, skipped = [], []
    for e in employees:
        reason = _in_month(e, first, last)
        if reason:
            skipped.append({"employee_id": e["id"], "reason": reason})
            continue
        try:
            row = _row_for(e, business, year, month, first, last)
        except (ValueError, TypeError, WageTableError) as err:
            log.error("급여 계산 오류 employee_id=%s: %s", e["id"], type(err).__name__)
            skipped.append({"employee_id": e["id"], "reason": "계산 오류"})
            continue
        row["basis"]["month_fingerprint"] = fingerprint
        row["calculated_at"] = now
        rows.append(row)
    store.replace_draft_payroll(year_month, rows)
    log.info("급여 계산 %s: %d행, 제외 %d명", year_month, len(rows), len(skipped))
    return _present(year_month, store.month_status(year_month), store.get_payroll(year_month), employees, skipped)


def finalize_month(store, year_month: str) -> dict:
    """저장된 draft를 그대로 확정한다 (새로 계산하지 않음). 계산 뒤 직원·사업장 값이 바뀌었으면 ConflictError."""
    year, month = parse_month(year_month)
    status = store.month_status(year_month)
    if status == "finalized":
        raise ConflictError(f"{year_month}은 이미 확정되었습니다.")
    if status == "none":
        raise BusinessRuleError(f"{year_month} 급여를 먼저 계산하세요.")
    first, last = _month_bounds(year, month)

    def verify() -> None:  # 저장소가 확정과 같은 잠금·트랜잭션 안에서 부른다
        current = _month_fingerprint(store.list_employees(), store.get_business(), first, last)
        if any(r["basis"].get("month_fingerprint") != current for r in store.get_payroll(year_month)):
            raise ConflictError(STALE_MESSAGE)

    now = now_kst()
    try:
        count = store.finalize_payroll(year_month, now, verify)
    except NotFoundError as e:
        raise BusinessRuleError(str(e)) from e
    log.info("급여 확정 %s: %d행", year_month, count)
    return {"year_month": year_month, "status": "finalized", "finalized_at": now, "row_count": count}


def read_month(store, year_month: str) -> dict:
    """저장값만 읽는다. 어떤 경우에도 계산 도구를 부르지 않는다."""
    parse_month(year_month)
    return _present(year_month, store.month_status(year_month), store.get_payroll(year_month), store.list_employees())

