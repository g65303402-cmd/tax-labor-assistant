"""AI 상담에서 등록 직원 정보를 도구 인자 기본값으로 채운다 (3단계 명세 "AI 상담과 직원 데이터 연결").

원칙: 직원 목록은 프롬프트에 넣지 않는다. 질문에 나온 직원 한 명의 등록 값(금액·시간·날짜·인원)만 로컬 LLM에 알려 주고,
LLM이 빠뜨린 도구 인자는 코드가 채운다. 안내만 줄 때 9B 모델이 월급을 되묻던 문제(2026-12 실사용) 때문에 바꿨다.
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
    profile: str | None = None  # LLM에 줄 등록 값 요약 (응답에는 넣지 않는다)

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
        # 시급제는 시급으로 비교한다 (월 환산값으로 비교하면 주 40시간 초과·5인 이상에서 '부족'으로 잘못 나온다: QA)
        "check_minimum_wage": {**({"hourly_wage": hourly} if hourly is not None and is_worker else {"monthly_wage": monthly}),
                               "weekly_hours": weekly, "employees": headcount},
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


_PROFILE_LABELS = {
    "monthly_wage": "월급(원)", "hourly_wage": "시급(원)", "nontaxable": "비과세(원)", "dependents": "공제대상 가족 수(본인 포함)",
    "children": "8~20세 자녀 수", "weekly_hours": "주 소정근로시간", "employees": "상시 근로자 수",
    "company_size": "사업장 규모", "service_months": "근속 개월 수", "start_date": "입사일",
    "last_work_date": "마지막 근무일", "payment": "프리랜서 지급액(원)",
}


def profile_text(employee: dict, business: dict | None, today: date | None = None) -> str:
    """LLM에 줄 등록 정보 요약 (도구 인자 이름 = 값). 로컬 LLM에서만 쓴다 (/chat이 허용 조건을 확인).

    실사용에서 9B 모델이 "등록돼 있으니 묻지 말라"는 안내만으로는 도구를 부르지 않고 월급을 되물었다.
    값을 주면 도구 인자로 그대로 넣는다. 이름·연락처 등 식별 정보는 넣지 않는다.
    """
    merged: dict = {}
    for tool in ("net_pay", "check_minimum_wage", "annual_leave_days", "severance_pay", "weekly_holiday_pay",
                 "freelancer_withholding"):
        for key, value in defaults_for(tool, employee, business, today).items():
            merged.setdefault(key, value)
    lines = [f"- {key} ({_PROFILE_LABELS.get(key, key)}): {value}" for key, value in merged.items()]
    return "\n".join(lines)


def used_fields(tool: str, args: dict, employee: dict, business: dict | None, today: date | None = None) -> list[str]:
    """도구 인자 가운데 등록 값과 같은 것 (LLM이 넣었든 코드가 채웠든). 배지에 보여 줄 필드 이름."""
    return [k for k, v in defaults_for(tool, employee, business, today).items() if args.get(k) == v]


# 금액·시간 인자는 0이면 "모름"으로 본다. 실사용에서 LLM이 등록 직원 월급을 몰라 0을 넣었다
_ZERO_MEANS_EMPTY = {"monthly_wage", "hourly_wage", "weekly_hours"}


def _empty(value: object, key: str = "") -> bool:
    if key in _ZERO_MEANS_EMPTY and value == 0:
        return True
    return value is None or value == "" or value == []


def fill(tool: str, args: dict, employee: dict, business: dict | None, today: date | None = None) -> tuple[dict, list[str]]:
    """비어 있는 인자만 직원 값으로 채운다. (새 인자, 채운 인자 이름들).

    예외: 월급제 직원의 최저임금 확인에서는 LLM이 넣은 시급을 버리고 등록 월급으로 비교한다.
    """
    filled: list[str] = []
    merged = dict(args)
    if tool == "check_minimum_wage" and employee.get("wage_type") == "monthly":
        # 월급제 직원: 시급이 월급보다 우선이라, LLM이 참고값(최저시급 등)을 시급으로 넣으면 등록 월급이 무시된다 (QA)
        merged.pop("hourly_wage", None)
    for key, value in defaults_for(tool, employee, business, today).items():
        if _empty(merged.get(key), key):
            merged[key] = value
            filled.append(key)
    return merged, filled
