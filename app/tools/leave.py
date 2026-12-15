"""연차 유급휴가 일수 계산 (근로기준법 제60조, 제18조 제3항, 제11조).

LLM이 직접 계산하면 틀린다: 6일차 평가에서 "3년 근무 = 20일"(정답 16일)이 나와서 도구로 옮겼다.
표준 라이브러리만 사용한다.

규칙
- 상시 5인 미만 사업장: 제60조 적용 제외 (제11조, 시행령 [별표 1]) → 법정 연차 없음
- 1주 소정근로시간 15시간 미만: 제60조 적용 제외 (제18조 제3항)
- 계속근로 1년 미만: 1개월 개근 시 1일, 최대 11일 (제60조 제2항)
- 1년 이상 + 직전 1년 80% 이상 출근: 15일 (제1항)
  3년 이상: 최초 1년을 초과하는 계속근로 매 2년에 1일 가산, 최대 25일 (제4항) → 15 + (근속연수 - 1) // 2
- 1년 이상이지만 직전 1년 80% 미만 출근: 1개월 개근 시 1일 (제2항)
- 단시간 근로자(주 15~40시간): 시간 단위로 비례 = 일수 × (주 소정근로시간 ÷ 40) × 8시간
  (시행령 [별표 2]. 받아 둔 법령 PDF에는 별표 내용이 없어 원문 대조가 필요하다)
"""
from __future__ import annotations

from dataclasses import dataclass, field

FULL_TIME_WEEKLY_HOURS = 40
MAX_DAYS = 25
FIRST_YEAR_MAX_DAYS = 11


@dataclass
class AnnualLeaveResult:
    applies: bool
    days: int
    hours: float  # 단시간 근로자는 시간 단위로 비례한다. 통상 근로자는 days × 8
    completed_years: int
    reason: str
    notes: list = field(default_factory=list)
    legal_basis: str = "근로기준법 제60조, 제18조 제3항, 제11조, 같은 법 시행령 [별표 1]·[별표 2]"


def annual_leave_days(
    employees: int,
    service_months: int | None = None,
    weekly_hours: float | None = None,
    attended_80_percent: bool = True,
    months_fully_attended: int | None = None,
) -> AnnualLeaveResult:
    """연차 일수를 계산한다.

    - employees: 상시 근로자 수 (사업주 제외)
    - service_months: 계속근로 개월 수 (예: 3년 → 36). 5인 미만이면 없어도 된다 (어차피 적용 제외)
    - weekly_hours: 1주 소정근로시간. 없으면 40시간으로 가정하고 notes에 적는다
    - attended_80_percent: 직전 1년 출근율 80% 이상인지 (1년 이상 근무자에게만 의미)
    - months_fully_attended: 개근한 달 수. 1년 미만이거나 80% 미만일 때 쓴다. 모르면 생략(모든 달 개근으로 가정)
    """
    assumed_full_time = weekly_hours is None
    if assumed_full_time:
        # 필수 입력으로 두면 모델이 질문에 없는 근로시간을 되묻고 계산을 안 했다 (2026-12-15 평가). 대신 가정을 결과에 밝힌다
        weekly_hours = FULL_TIME_WEEKLY_HOURS
    if employees < 0 or weekly_hours <= 0 or (service_months is not None and service_months < 0):
        raise ValueError("근속 개월·근로자 수는 0 이상, 주 소정근로시간은 0보다 커야 합니다.")
    years = (service_months or 0) // 12

    if employees < 5:
        return AnnualLeaveResult(
            False, 0, 0.0, years,
            f"상시 근로자 {employees}명으로 5인 미만이라 연차휴가 규정(제60조)이 적용되지 않습니다.",
            ["법정 의무는 없지만 사업주가 취업규칙·근로계약으로 자율적으로 줄 수 있습니다."],
        )
    if weekly_hours < 15:
        return AnnualLeaveResult(
            False, 0, 0.0, years,
            f"1주 소정근로시간이 {weekly_hours:g}시간으로 15시간 미만이라 연차휴가가 적용되지 않습니다 (제18조 제3항).",
        )

    if service_months is None:
        # 5인 이상·주 15시간 이상이면 근속 기간이 있어야 계산된다 → LLM이 이 메시지를 보고 되묻는다
        raise ValueError("연차 일수를 계산하려면 계속근로 기간(service_months)이 필요합니다. 사용자에게 근속 기간을 물어보세요.")

    notes = []
    if assumed_full_time:
        notes.append("주 근로시간을 받지 못해 주 40시간(통상 근로자)으로 계산했습니다. 단시간 근로자라면 주 근로시간을 넣어 다시 계산해야 합니다.")
    if years < 1:
        attended = service_months if months_fully_attended is None else months_fully_attended
        if months_fully_attended is None:
            notes.append(f"근무한 {service_months}개월을 모두 개근했다고 가정했습니다.")
        days = min(attended, FIRST_YEAR_MAX_DAYS, service_months)
        reason = f"계속근로 1년 미만: 1개월 개근마다 1일 (최대 {FIRST_YEAR_MAX_DAYS}일)."
    elif not attended_80_percent:
        # 출근율 80% 미만인데 12개월 개근을 가정하면 실제보다 많이 안내한다 (QA 지적) → 개근한 달 수를 묻게 한다
        if months_fully_attended is None:
            raise ValueError("출근율 80% 미만이면 개근한 달 수만큼 연차가 생깁니다. 사용자에게 개근한 달 수(months_fully_attended)를 물어보세요.")
        days = min(months_fully_attended, 12)
        reason = "직전 1년 출근율 80% 미만: 1개월 개근마다 1일 (제60조 제2항)."
    else:
        days = min(15 + (years - 1) // 2, MAX_DAYS)
        reason = f"계속근로 {years}년, 출근율 80% 이상: 기본 15일" + (
            f" + 가산 {days - 15}일 (최초 1년 초과 근속 2년마다 1일, 최대 {MAX_DAYS}일)." if days > 15 else "."
        )
        if years == 1:
            notes.append("1년을 꽉 채우고 바로 퇴사하면 15일이 생기지 않는다는 판례가 있습니다. 1년 근무를 마친 다음 날에도 재직해야 합니다.")

    hours = days * 8 * min(weekly_hours, FULL_TIME_WEEKLY_HOURS) / FULL_TIME_WEEKLY_HOURS
    if weekly_hours < FULL_TIME_WEEKLY_HOURS:
        notes.append(
            f"단시간 근로자라 시간 단위로 비례합니다: {days}일 × ({weekly_hours:g}÷40) × 8시간 = {hours:g}시간 (시행령 [별표 2])."
        )
    return AnnualLeaveResult(True, days, round(hours, 2), years, reason, notes)


TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "annual_leave_days",
        "description": (
            "연차 유급휴가가 며칠(단시간 근로자는 몇 시간) 생기는지, 또는 연차 의무가 있는지 계산한다. 연차는 직접 계산하지 말고 이 도구를 쓴다. "
            "상시 근로자 수만 알아도 호출한다 (5인 미만이면 근속 기간 없이 '의무 없음'이 나온다). 결과에 hours가 있으면 시간 단위로 안내한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "service_months": {"type": "integer", "description": "계속근로 개월 수 (예: 3년 → 36, 1년 6개월 → 18). 모르면 생략"},
                "employees": {
                    "type": "integer",
                    "description": "상시 근로자 수 (사업주 제외). 연차는 5인 이상인지만 중요하므로 '5명 넘는다'처럼 말하면 5를 넣고 정확한 인원은 묻지 않는다",
                },
                "weekly_hours": {
                    "type": "number",
                    "description": "1주 소정근로시간. 질문에 나오면 반드시 그 값(예: 주 20시간 → 20). 질문에 없으면 생략하고 묻지 않는다(주 40시간으로 계산)",
                },
                "attended_80_percent": {
                    "type": "boolean",
                    "description": "직전 1년 출근율 80% 이상인지. 사용자가 출근율이 낮다고 말한 경우에만 false, 언급 없으면 생략",
                },
                "months_fully_attended": {"type": "integer", "description": "개근한 달 수. 사용자가 말한 경우에만 넣는다"},
            },
            "required": ["employees"],
        },
    },
}
