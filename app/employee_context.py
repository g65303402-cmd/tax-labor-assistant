"""AI 상담에서 등록 직원 정보를 도구 인자 기본값으로 채운다 (3단계 명세 "AI 상담과 직원 데이터 연결").

원칙: 직원 목록을 프롬프트에 넣지 않고, LLM이 고른 도구의 비어 있는 인자만 코드가 채운다 (decisions.md 2번).
- 질문에 등록 직원 이름이 정확히 한 명 있을 때만 쓴다 (둘 이상이면 잘못된 사람의 급여를 말하지 않게 쓰지 않음).
- 사용자가 말했거나 LLM이 정한 값이 우선한다. 이름·주소 같은 식별 값은 채우지 않는다. 계약서 도구에는 채우지 않는다.
- 이 모듈은 저장소·LLM·관측 모듈을 불러오지 않는 순수 함수만 둔다. 허용 여부(데모·vllm 금지)는 /chat이 정한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.tools.payroll import monthly_standard_hours

AMBIGUOUS_NOTE = "질문에 해당하는 직원이 여러 명이라 등록 정보를 쓰지 않았습니다."
MIN_NAME_LEN = 2


@dataclass
class Match:
    employee: dict | None = None
    note: str | None = None  # 못 찾은 이유 (여러 명 일치)


@dataclass
class Usage:
    """응답에 넣는 사용 기록. 값은 넣지 않고 필드 이름만 남긴다."""

    employee_id: int | None
    fields: list[str] = field(default_factory=list)
    note: str | None = None

    def as_dict(self) -> dict:
        return {"employee_id": self.employee_id, "fields": sorted(set(self.fields)), "note": self.note}


def _norm(text: str) -> str:
    return "".join(str(text).split())


def find_employee(question: str, employees: list[dict]) -> Match:
    """질문에 이름이 들어 있는 등록 직원이 정확히 한 명이면 그 직원 (퇴사자 포함). 공백은 무시하고 비교한다."""
    q = _norm(question)
    hits = [e for e in employees if len(_norm(e.get("name", ""))) >= MIN_NAME_LEN and _norm(e["name"]) in q]
    # "김하늘B 실수령액"처럼 짧은 이름이 긴 이름 안에서만 맞았으면 짧은 이름은 뺀다.
    # 긴 이름을 지운 뒤에도 짧은 이름이 따로 남아 있으면 ("김하늘B와 김하늘") 둘 다 남겨 모호로 처리한다
    names = [_norm(e["name"]) for e in hits]

    def standalone(n: str) -> bool:
        rest = q
        for m in sorted({m for m in names if m != n and n in m}, key=len, reverse=True):
            rest = rest.replace(m, "\0")
        return n in rest

    hits = [e for e, n in zip(hits, names, strict=True) if standalone(n)]
    if len(hits) == 1:
        return Match(employee=hits[0])
    if len(hits) > 1:  # 같은 이름 직원이 둘 이상이거나 서로 다른 직원 둘을 함께 물음
        return Match(note=AMBIGUOUS_NOTE)
    return Match()


def _monthly_wage(e: dict) -> int | None:
    if e["wage_type"] == "monthly":
        return e["wage_amount"]
    if e.get("weekly_hours"):
        return e["wage_amount"] * monthly_standard_hours(e["weekly_hours"])
    return None


def _service_months(e: dict, today: date) -> int | None:
    start = date.fromisoformat(e["hire_date"])
    end = date.fromisoformat(e["termination_date"]) if e.get("termination_date") else today
    if end < start:
        return None
    months = (end.year - start.year) * 12 + (end.month - start.month) - (1 if end.day < start.day else 0)
    return max(months, 0)


def defaults_for(tool: str, employee: dict, business: dict | None, today: date | None = None) -> dict:
    """도구별로 채울 수 있는 인자 → 값. 인자 이름은 모두 registry.ALLOWED_ARGS에 있어야 한다 (테스트로 고정)."""
    business = business or {}
    e = employee
    is_worker = e["employment_type"] != "freelancer"
    monthly = _monthly_wage(e) if is_worker else None
    nontaxable = e.get("nontaxable", 0) if e["wage_type"] == "monthly" else 0
    hourly = e["wage_amount"] if e["wage_type"] == "hourly" else None
    weekly = e.get("weekly_hours")
    headcount = business.get("employee_count")
    company_size = business.get("company_size")
    values: dict[str, dict] = {
        "net_pay": {"monthly_wage": monthly, "nontaxable": nontaxable if is_worker else None,
                    "dependents": e.get("dependents") if is_worker else None,
                    "children": e.get("children") if is_worker else None, "company_size": company_size},
        "social_insurance": {"monthly_wage": monthly, "nontaxable": nontaxable if is_worker else None,
                             "company_size": company_size},
        "check_minimum_wage": {"monthly_wage": monthly, "weekly_hours": weekly, "employees": headcount},
        "weekly_holiday_pay": {"hourly_wage": hourly, "weekly_hours": weekly},
        "overtime_pay": {"hourly_wage": hourly, "employees": headcount},
        "annual_leave_days": {"service_months": _service_months(e, today or date.today()) if is_worker else None,
                              "weekly_hours": weekly, "employees": headcount},
        "severance_pay": {"start_date": e["hire_date"] if is_worker else None,
                          "last_work_date": e.get("termination_date") if is_worker else None,
                          "monthly_wage": monthly, "weekly_hours": weekly, "employees": headcount},
        "freelancer_withholding": {"payment": e["wage_amount"] if not is_worker else None},
    }
    return {k: v for k, v in values.get(tool, {}).items() if v is not None}


def _empty(value: object) -> bool:
    return value is None or value == "" or value == []


def fill(tool: str, args: dict, employee: dict, business: dict | None, today: date | None = None) -> tuple[dict, list[str]]:
    """비어 있는 인자만 직원 값으로 채운다. (새 인자, 채운 인자 이름들)."""
    filled: list[str] = []
    merged = dict(args)
    for key, value in defaults_for(tool, employee, business, today).items():
        if _empty(merged.get(key)):
            merged[key] = value
            filled.append(key)
    return merged, filled
