"""직원·사업장 입력 모델 (pydantic). 저장소는 이 모델을 통과한 값만 받는다.

- 알 수 없는 필드는 거절한다 (extra="forbid"). 주민등록번호·계좌번호 같은 칸은 아예 없다 (D10).
- 금액은 정수 원만 받는다 (문자열·소수는 거절, strict).
- 계약서 도구(generate_employment_contract)와 같은 이름·같은 값 집합을 써서 3단계 계약서함이 그대로 쓴다.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.pii import SENSITIVE_ID_MESSAGE, contains_sensitive_id
from app.tools.rates import EMPLOYMENT_STABILITY_RATES
from app.tools.tax_rates import CURRENT as TAX_RATES

DAYS = ("월", "화", "수", "목", "금", "토", "일")
_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

Money = Annotated[int, Field(strict=True)]
CompanySize = Literal[tuple(EMPLOYMENT_STABILITY_RATES)]  # type: ignore[valid-type]  # 4대보험 도구와 같은 값 집합
Industry = Literal[tuple(TAX_RATES.value_added_ratios)]  # type: ignore[valid-type]  # 부가세 도구와 같은 값 집합


def _iso_date(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not _DATE.match(value):
        raise ValueError(f"{field}는 YYYY-MM-DD 형식이어야 합니다.")
    try:
        date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"{field}가 없는 날짜입니다.") from e
    return value


def _clean_text(value: str | None) -> str | None:
    """앞뒤 공백을 지우고, 주민등록번호·계좌번호 형태가 있으면 거절한다. 빈 문자열은 None."""
    if value is None:
        return None
    value = value.strip()
    if contains_sensitive_id(value):
        raise ValueError(SENSITIVE_ID_MESSAGE)
    return value or None


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BusinessIn(_Strict):
    name: str = Field(max_length=50)
    address: str = Field(default="", max_length=100)
    employee_count: Money = Field(ge=0, le=100_000)  # 상시 근로자 수
    tax_type: Literal["general", "simplified"]  # vat_estimate의 taxpayer_type
    industry: Industry | None = None  # 간이과세자 업종 (vat_estimate의 industry)
    company_size: CompanySize = "under_150"

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _clean_text(v) or ""
        if not v:
            raise ValueError("사업장 이름을 입력하세요.")
        return v

    @field_validator("address")
    @classmethod
    def _address(cls, v: str) -> str:
        return _clean_text(v) or ""


class EmployeeIn(_Strict):
    name: str = Field(max_length=30)
    employment_type: Literal["employee", "part_time", "freelancer"]
    hire_date: str
    termination_date: str | None = None
    wage_type: Literal["monthly", "hourly"]
    wage_amount: Money = Field(ge=1, le=100_000_000)  # 월급 또는 시급 (계약서 도구 범위와 같음)
    weekly_hours: float | None = Field(default=None, gt=0, le=80)  # 비우면 근무 요일·시간으로 계산
    work_days: list[str] = Field(default_factory=list, max_length=7)
    start_time: str | None = None
    end_time: str | None = None
    break_minutes: Money = Field(default=0, ge=0, le=1440)
    workplace: str | None = Field(default=None, max_length=100)  # 비우면 계약서에 사업장 주소를 쓴다
    job_description: str | None = Field(default=None, max_length=100)
    pay_day: Money | None = Field(default=None, ge=1, le=31)
    contract_type: Literal["permanent", "fixed_term"] = "permanent"
    end_date: str | None = None
    weekly_holiday: Literal["월", "화", "수", "목", "금", "토", "일"] | None = None
    pay_method: str = Field(default="근로자 명의 예금통장에 입금", max_length=100)
    social_insurance: bool = True
    dependents: Money = Field(default=1, ge=1, le=100)  # 공제대상가족, 본인 포함
    children: Money = Field(default=0, ge=0, le=100)  # 8세 이상 20세 이하 자녀
    nontaxable: Money = Field(default=0, ge=0, le=100_000_000)  # 월 비과세액 (식대 등)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _clean_text(v) or ""
        if not v:
            raise ValueError("이름을 입력하세요.")
        return v

    @field_validator("workplace", "job_description")
    @classmethod
    def _texts(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @field_validator("pay_method")
    @classmethod
    def _pay_method(cls, v: str) -> str:
        return _clean_text(v) or "근로자 명의 예금통장에 입금"

    @field_validator("hire_date", "termination_date", "end_date")
    @classmethod
    def _dates(cls, v: str | None, info) -> str | None:
        return _iso_date(v, info.field_name)

    @field_validator("start_time", "end_time")
    @classmethod
    def _times(cls, v: str | None, info) -> str | None:
        if v is not None and not _TIME.match(v):
            raise ValueError(f"{info.field_name}는 HH:MM 형식(00:00~23:59)이어야 합니다.")
        return v

    @field_validator("work_days")
    @classmethod
    def _days(cls, v: list[str]) -> list[str]:
        if any(d not in DAYS for d in v):
            raise ValueError("근무 요일은 월·화·수·목·금·토·일 중에서 고르세요.")
        if len(set(v)) != len(v):
            raise ValueError("근무 요일이 중복되었습니다.")
        return sorted(v, key=DAYS.index)

    @model_validator(mode="after")
    def _rules(self) -> EmployeeIn:
        if self.termination_date and self.termination_date < self.hire_date:
            raise ValueError("퇴사일이 입사일보다 이릅니다.")
        if self.children > self.dependents - 1:
            raise ValueError("자녀 수는 공제대상가족 수(본인 포함)보다 적어야 합니다.")
        if self.wage_type == "monthly" and self.nontaxable > self.wage_amount:
            raise ValueError("비과세액이 월급보다 큽니다.")
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError("출근·퇴근 시간은 함께 입력하세요.")
        if self.start_time and self.end_time and _minutes(self.end_time) <= _minutes(self.start_time):
            raise ValueError("퇴근 시간은 출근 시간보다 늦어야 합니다 (밤을 넘기는 근무는 지원하지 않습니다).")
        if self.contract_type == "permanent" and self.end_date:
            raise ValueError("기간의 정함이 없는 계약에는 계약 종료일을 넣지 않습니다.")
        if self.contract_type == "fixed_term" and not self.end_date:
            raise ValueError("기간제 계약은 계약 종료일이 필요합니다.")
        if self.end_date and self.end_date < self.hire_date:
            raise ValueError("계약 종료일이 입사일보다 이릅니다.")
        if self.employment_type == "freelancer" and self.wage_type == "hourly":
            raise ValueError("프리랜서는 월 보수액(monthly)만 지원합니다.")
        if self.weekly_hours is None and self.work_days and self.start_time and self.end_time:
            daily = _minutes(self.end_time) - _minutes(self.start_time) - self.break_minutes
            if daily <= 0:
                raise ValueError("휴게시간이 근무시간보다 깁니다.")
            hours = round(len(self.work_days) * daily / 60, 2)
            if hours > 80:
                raise ValueError("주 근로시간이 80시간을 넘습니다.")
            self.weekly_hours = hours
        if self.wage_type == "hourly" and self.weekly_hours is None:
            raise ValueError("시급제는 주 소정근로시간 또는 근무 요일·출퇴근 시간이 필요합니다.")
        return self


class FinalizeIn(_Strict):
    confirm: Literal[True]  # 확정은 되돌릴 수 없어 명시적인 확인을 받는다
