"""근로계약서 생성 도구 (고용노동부 표준근로계약서 구성을 따른다).

- 근로기준법 제17조가 서면으로 명시하라고 정한 항목(임금·소정근로시간·휴일·연차)이 빠지면 계약서를 만들지 않고
  missing_fields로 돌려준다. 에이전트는 이 목록을 보고 사장님에게 되묻는다.
- 휴게시간, 최저임금, 근로시간 한도처럼 법 위반 소지가 있는 내용은 warnings로 알려준다.
- 계약서 본문은 LLM이 다시 쓰지 않도록 API 응답의 documents로 따로 내보낸다 (app/agent.py).

표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from app.tools.payroll import check_minimum_wage, weekly_holiday_hours
from app.tools.rates import CURRENT

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
CONTRACT_TYPES = {"permanent": "기간의 정함이 없는 근로계약", "fixed_term": "기간의 정함이 있는 근로계약"}
WAGE_TYPES = {"hourly": "시급", "monthly": "월급"}

# 계약서를 만들 때 반드시 있어야 하는 값 → 되묻기용 한국어 이름
REQUIRED = {
    "employer_name": "사업장(사업주) 이름",
    "employee_name": "근로자 이름",
    "start_date": "근로 시작일",
    "workplace": "근무 장소",
    "job_description": "업무 내용",
    "work_days": "근무 요일",
    "start_time": "출근 시각",
    "end_time": "퇴근 시각",
    "wage_amount": "임금 액수",
    "pay_day": "임금 지급일",
    "employees": "상시 근로자 수(이번에 뽑는 직원 포함, 사장님 제외)",
}

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "generate_employment_contract",
        "description": (
            "근로계약서 초안을 만든다. 사용자가 말하지 않은 값은 지어내지 말고 비워 둔다. "
            "결과의 missing_fields가 있으면 그 항목을 사용자에게 물어본 뒤 다시 호출한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "employer_name": {"type": "string", "description": "사업장 또는 사업주 이름"},
                "employee_name": {"type": "string", "description": "근로자 이름"},
                "start_date": {"type": "string", "description": "근로 시작일 YYYY-MM-DD"},
                "end_date": {"type": "string", "description": "근로 종료일 YYYY-MM-DD (기간제만)"},
                "contract_type": {"type": "string", "enum": list(CONTRACT_TYPES), "description": "사용자가 계약 기간이나 종료일을 말했을 때만 fixed_term. 알바라는 말만으로는 정하지 말고 비워 둔다 (기본 permanent)"},
                "workplace": {"type": "string", "description": "근무 장소"},
                # 설명이 "업무 내용"뿐일 때는 모델이 "홀 서빙"을 너무 짧다고 보고 빼먹은 뒤 다시 물었다 (6번 중 3~4번)
                "job_description": {"type": "string", "description": "업무 내용. 사용자가 말한 표현을 그대로 넣는다(예: '홀 서빙', '계산대'). 짧아도 충분하며 더 구체적으로 묻지 않는다"},
                "work_days": {"type": "array", "items": {"type": "string", "enum": WEEKDAYS}, "description": "근무 요일"},
                "start_time": {"type": "string", "description": "출근 시각 HH:MM"},
                "end_time": {"type": "string", "description": "퇴근 시각 HH:MM"},
                "break_minutes": {"type": "integer", "description": "하루 휴게시간(분)"},
                "wage_type": {"type": "string", "enum": list(WAGE_TYPES), "description": "hourly=시급, monthly=월급"},
                "wage_amount": {"type": "integer", "description": "시급 또는 월급 액수(원)"},
                "pay_day": {"type": "integer", "description": "매월 임금 지급일(1~31)"},
                "employees": {"type": "integer", "description": "상시 근로자 수 (이번 직원 포함, 사업주 제외)"},
                "weekly_holiday": {"type": "string", "enum": WEEKDAYS, "description": "주휴일 요일. 모르면 비워 두면 쉬는 날 중에서 자동 지정"},
                "social_insurance": {"type": "boolean", "description": "4대보험 가입 여부, 기본 true"},
            },
            "required": [],
        },
    },
}


@dataclass
class ContractResult:
    ready: bool
    missing_fields: list[str]
    warnings: list[str]
    summary: dict = field(default_factory=dict)
    contract_markdown: str = ""
    legal_basis: str = "근로기준법 제17조, 제54조, 제55조, 제60조, 같은 법 시행령 제8조"


def _minutes(hhmm: str) -> int:
    t = datetime.strptime(hhmm.strip(), "%H:%M")
    return t.hour * 60 + t.minute


def _won(n: float) -> str:
    return f"{int(n):,}원"


def generate_employment_contract(
    employer_name: str = "",
    employee_name: str = "",
    start_date: str = "",
    workplace: str = "",
    job_description: str = "",
    work_days: list[str] | None = None,
    start_time: str = "",
    end_time: str = "",
    break_minutes: int = 0,
    wage_type: str = "hourly",
    wage_amount: int = 0,
    pay_day: int = 0,
    employees: int | None = None,
    contract_type: str = "",
    end_date: str = "",
    weekly_holiday: str = "",
    pay_method: str = "근로자 명의 예금통장에 입금",
    social_insurance: bool = True,
) -> ContractResult:
    """근로계약서를 만든다. 필수값이 빠지면 ready=False와 함께 missing_fields를 돌려준다."""
    # LLM이 "다온마트(대전 서구)"를 통째로 사업장 이름에 넣고 근무 장소를 비우는 경우가 있어 코드로 나눈다
    m = re.match(r"^\s*(.+?)\s*[(（](.+)[)）]\s*$", employer_name or "")
    if m and not workplace:
        employer_name, workplace = m.group(1), m.group(2)
    values = {
        "employer_name": employer_name, "employee_name": employee_name, "start_date": start_date,
        "workplace": workplace, "job_description": job_description, "work_days": work_days,
        "start_time": start_time, "end_time": end_time, "wage_amount": wage_amount, "pay_day": pay_day,
        "employees": employees,
    }
    # employees는 0(첫 직원)도 정상값이라 None일 때만 빠진 것으로 본다
    missing = [
        label for key, label in REQUIRED.items()
        if values[key] is None or (key != "employees" and values[key] in ("", 0, []))
    ]
    contract_type = contract_type or ("fixed_term" if end_date else "permanent")
    ignored_end_date = ""
    if contract_type == "permanent" and end_date:  # "기간의 정함 없음"인데 종료일이 찍히는 모순을 막는다
        ignored_end_date, end_date = end_date, ""
    if contract_type == "fixed_term" and not end_date:
        missing.append("근로 종료일 (기간을 정하지 않는 계약이면 '정함 없음'이라고 답하면 됨)")
    if contract_type not in CONTRACT_TYPES:
        raise ValueError(f"contract_type은 {list(CONTRACT_TYPES)} 중 하나여야 합니다.")
    if wage_type not in WAGE_TYPES:
        raise ValueError(f"wage_type은 {list(WAGE_TYPES)} 중 하나여야 합니다.")
    if missing:
        return ContractResult(False, missing, [])

    bad_days = [d for d in work_days if d not in WEEKDAYS]
    if bad_days:
        raise ValueError(f"work_days는 {WEEKDAYS} 중에서 골라야 합니다: {bad_days}")
    days = sorted(set(work_days), key=WEEKDAYS.index)
    if not weekly_holiday:  # 정하지 않았으면 일요일, 일요일에 일하면 쉬는 날 중 첫 요일
        weekly_holiday = next((d for d in ["일", *WEEKDAYS[:-1]] if d not in days), "일")
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date) if end_date else None
    if end and end < start:
        raise ValueError("근로 종료일이 시작일보다 앞섭니다.")
    if not 1 <= pay_day <= 31:
        raise ValueError("pay_day는 1~31 사이여야 합니다.")
    # 터무니없는 값으로 계약서가 만들어지지 않게 범위를 확인한다 (보안 감사 지적: 임금 10^30원도 통과)
    if not 1 <= wage_amount <= 100_000_000:
        raise ValueError("임금 액수는 1원~1억 원 사이여야 합니다.")
    if not 0 <= (employees or 0) <= 100_000:
        raise ValueError("상시 근로자 수가 올바르지 않습니다.")
    if not 0 <= break_minutes <= 24 * 60:
        raise ValueError("휴게시간(분)이 올바르지 않습니다.")

    # 근로시간 (자정을 넘기는 근무도 처리)
    span = (_minutes(end_time) - _minutes(start_time)) % (24 * 60)
    daily_hours = (span - break_minutes) / 60
    if daily_hours <= 0:
        raise ValueError("휴게시간을 빼면 근로시간이 0 이하입니다.")
    weekly_hours = daily_hours * len(days)
    small = employees < 5

    warnings = []
    if ignored_end_date:
        warnings.append(
            f"기간의 정함이 없는 계약이라 종료일({ignored_end_date})은 넣지 않았습니다. 기간제라면 계약 유형을 기간제로 알려주세요."
        )
    # 휴게 (제54조, 5인 미만에도 적용)
    required_break = 60 if daily_hours >= 8 else 30 if daily_hours >= 4 else 0
    if break_minutes < required_break:
        warnings.append(
            f"하루 {daily_hours:g}시간 근무면 휴게시간을 {required_break}분 이상 줘야 합니다 (근로기준법 제54조). 현재 {break_minutes}분."
        )
    # 근로시간 한도 (제50조·제53조, 5인 미만 적용 제외)
    if not small and (daily_hours > 8 or weekly_hours > 40):
        warnings.append(
            "1일 8시간·1주 40시간을 넘는 부분은 연장근로입니다. 근로자와 합의가 필요하고 통상임금의 50%를 가산해야 합니다 "
            "(근로기준법 제53조·제56조). 연장근로는 1주 12시간까지입니다."
        )
        if weekly_hours > 52:
            warnings.append(f"1주 근로시간이 {weekly_hours:g}시간으로 법정 한도(52시간)를 넘습니다.")
    # 주휴일 (제55조)
    if weekly_hours >= 15 and weekly_holiday in days:
        warnings.append(f"주휴일({weekly_holiday}요일)이 근무 요일과 겹칩니다. 근무하지 않는 날로 정해야 합니다.")
    # 최저임금
    if wage_type == "hourly":
        if wage_amount < CURRENT.minimum_hourly_wage:
            warnings.append(f"시급 {_won(wage_amount)}은 {CURRENT.year}년 최저임금 {_won(CURRENT.minimum_hourly_wage)}보다 적습니다.")
    else:
        mw = check_minimum_wage(wage_amount, weekly_hours, employees=employees)
        if not mw.compliant:
            warnings.append(
                f"월급 {_won(wage_amount)}은 주 {weekly_hours:g}시간 기준 최저 월급 {_won(mw.minimum_monthly)}보다 "
                f"{_won(mw.shortfall_monthly)} 적습니다."
            )
    # 기간제 2년 초과 (기간제법 제4조)
    if end and (end - start).days > 730:
        warnings.append(
            "기간제 근로자를 2년 넘게 쓰면 기간의 정함이 없는 근로자로 봅니다 (기간제법 제4조). "
            "상시 4인 이하 사업장의 적용 여부는 노무사와 확인하세요."
        )

    holiday_hours = weekly_holiday_hours(weekly_hours)
    # LLM이 이유를 지어내지 않도록, 적용·미적용 판단과 근거를 문장으로 정해서 넘긴다
    facts = []
    if weekly_hours < 15:
        facts.append(f"1주 {weekly_hours:g}시간으로 15시간 미만이라 주휴수당·연차휴가가 없고, 퇴직금 대상도 아님 (근로기준법 제18조 제3항, 퇴직급여법 제4조)")
    else:
        facts.append(f"1주 {weekly_hours:g}시간이라 주휴수당 대상, 주휴일은 매주 {weekly_holiday}요일에 {holiday_hours:g}시간분 (근로기준법 제55조)")
    if small:
        facts.append(f"상시 {employees}명으로 5인 미만이라 연장·야간·휴일 가산수당과 연차휴가 규정이 적용되지 않음 (근로기준법 제11조)")
        facts.append("5인 미만이어도 휴게시간·최저임금·근로계약서 교부, 그리고 주 15시간 이상 근로자의 주휴수당은 똑같이 지켜야 함")
    summary = {
        "facts": facts,
        "daily_hours": round(daily_hours, 2),
        "weekly_hours": round(weekly_hours, 2),
        "weekly_holiday_hours": round(holiday_hours, 2),
        "annual_leave_applies": not small and weekly_hours >= 15,
        "small_workplace": small,
    }
    markdown = _render(
        employer_name, employee_name, start, end, contract_type, workplace, job_description, days, start_time, end_time,
        break_minutes, weekly_holiday, wage_type, wage_amount, pay_day, pay_method, social_insurance, summary,
    )
    return ContractResult(True, [], warnings, summary, markdown)


def _render(employer, employee, start, end, contract_type, workplace, job, days, start_time, end_time, break_minutes,
            weekly_holiday, wage_type, wage_amount, pay_day, pay_method, social_insurance, s) -> str:
    period = f"{start:%Y년 %m월 %d일}부터 " + (f"{end:%Y년 %m월 %d일}까지" if end else "기간의 정함 없이")
    if s["weekly_holiday_hours"] > 0:
        holiday = f"매주 {weekly_holiday}요일 (유급, 1주 소정근로일 개근 시 {s['weekly_holiday_hours']:g}시간분 지급)"
    else:
        holiday = "1주 소정근로시간이 15시간 미만이라 유급 주휴일이 적용되지 않음 (근로기준법 제18조 제3항)"
    if s["annual_leave_applies"]:
        leave = "근로기준법 제60조에서 정하는 바에 따라 부여함"
    elif s["small_workplace"]:
        leave = "상시 근로자 5인 미만 사업장으로 근로기준법 제60조가 적용되지 않음 (사업주가 자율적으로 부여할 수 있음)"
    else:
        leave = "1주 소정근로시간이 15시간 미만이라 적용되지 않음 (근로기준법 제18조 제3항)"
    overtime = (
        "연장·야간·휴일근로 시 근로기준법 제56조에 따라 가산임금을 지급함"
        if not s["small_workplace"]
        else "연장·야간·휴일근로 시 근로한 시간에 대한 임금을 지급함 (5인 미만 사업장은 가산임금 의무 없음)"
    )
    insurance = "☑ 고용보험 ☑ 산재보험 ☑ 국민연금 ☑ 건강보험" if social_insurance else "□ 고용보험 □ 산재보험 □ 국민연금 □ 건강보험"
    return f"""# {"단시간 " if s["weekly_hours"] < 40 else ""}근로계약서

**{employer}** (이하 "사업주")와(과) **{employee}** (이하 "근로자")은(는) 다음과 같이 근로계약을 체결한다.

1. **근로계약기간**: {period} ({CONTRACT_TYPES[contract_type]})
2. **근무 장소**: {workplace}
3. **업무 내용**: {job}
4. **소정근로시간**: {start_time}부터 {end_time}까지 (휴게시간 {break_minutes}분), 1일 {s["daily_hours"]:g}시간
5. **근무일**: 매주 {", ".join(days)}요일 (주 {len(days)}일, 1주 {s["weekly_hours"]:g}시간)
6. **주휴일**: {holiday}
7. **임금**
   - {WAGE_TYPES[wage_type]}: {_won(wage_amount)}
   - 임금 지급일: 매월 {pay_day}일 (휴일인 경우 전일 지급)
   - 지급 방법: {pay_method}
   - {overtime}
8. **연차유급휴가**: {leave}
9. **사회보험 적용 여부**: {insurance}
10. **근로계약서 교부**: 사업주는 근로계약을 체결함과 동시에 본 계약서를 사본하여 근로자의 교부요구와 관계없이 근로자에게 교부함 (근로기준법 제17조)
11. **기타**: 이 계약에 정함이 없는 사항은 근로기준법령에 의함

{date.today():%Y년 %m월 %d일}

| 구분 | 사업주 | 근로자 |
|---|---|---|
| 이름 | {employer} | {employee} |
| 서명 | (서명) | (서명) |

> 이 계약서는 참고용 초안입니다. 서명 전 노무사 검토를 권장합니다.
"""
