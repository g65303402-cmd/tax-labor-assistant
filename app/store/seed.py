"""공개 데모 시드: 모두 가상 데이터 (실제 인물·사업장 아님). 이름 앞에 '샘플'을 붙여 표시한다.

seed_store()는 부를 때마다 새 dict를 만들어 넣으므로 세션끼리 객체를 공유하지 않는다.
지난 3개월 확정 급여와 샘플 김하늘 계약서 1건도 함께 넣는다.
"""
from __future__ import annotations

import logging
from datetime import datetime

from app.store import KST, now_kst
from app.store.models import BusinessIn, EmployeeIn

log = logging.getLogger(__name__)
HISTORY_MONTHS = 3  # 확정 급여를 미리 넣을 지난 달 수 (대시보드·급여대장이 비어 보이지 않게)
EARLIEST_MONTH = "2026-03"  # 가장 빠른 샘플 입사월. 이보다 앞선 달은 넣지 않는다
LATEST_MONTH = "2026-12"  # 급여 계산이 지원하는 마지막 달 (2026년 요율만 있음). 이후 달은 넣지 않는다
CONTRACT_SEED_NAMES = ("샘플 김하늘",)  # 계약서를 미리 만들어 둘 직원 (샘플 이보람은 '미작성' 예시로 남긴다)

_WEEKDAYS = ["월", "화", "수", "목", "금"]


def seed_business() -> dict:
    return BusinessIn(
        name="샘플 다온분식", address="서울특별시 샘플구 예시로 1", employee_count=3,
        tax_type="simplified", industry="retail_food", company_size="under_150",
    ).model_dump()


def seed_employees() -> list[dict]:
    rows = [
        EmployeeIn(
            name="샘플 김하늘", employment_type="employee", hire_date="2026-03-02", wage_type="monthly",
            wage_amount=2_800_000, work_days=list(_WEEKDAYS), start_time="09:00", end_time="18:00", break_minutes=60,
            job_description="주방 보조", pay_day=10, dependents=3, children=1, nontaxable=200_000,
        ),
        EmployeeIn(
            name="샘플 이보람", employment_type="part_time", hire_date="2026-04-01", wage_type="hourly",
            wage_amount=11_000, work_days=["수", "목", "금", "토"], start_time="10:00", end_time="15:30",
            break_minutes=30, job_description="홀 서빙", pay_day=10, dependents=1,
        ),
        EmployeeIn(
            name="샘플 박서준", employment_type="freelancer", hire_date="2026-05-01", wage_type="monthly",
            wage_amount=1_500_000, job_description="메뉴판·홍보물 디자인", pay_day=25, social_insurance=False,
        ),
        EmployeeIn(
            name="샘플 최다은", employment_type="employee", hire_date="2026-03-02", termination_date="2026-10-31",
            wage_type="monthly", wage_amount=2_300_000, work_days=list(_WEEKDAYS), start_time="09:00",
            end_time="18:00", break_minutes=60, job_description="카운터", pay_day=10, dependents=1,
        ),
    ]
    return [r.model_dump() for r in rows]


def history_months(today: datetime | None = None) -> list[str]:
    """이번 달 바로 앞의 확정 급여 달들 (오래된 순). 지원 범위(2026-03~12) 밖의 달은 뺀다."""
    today = today or datetime.now(KST)
    year, month = today.year, today.month
    months = []
    for _ in range(HISTORY_MONTHS):
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        ym = f"{year:04d}-{month:02d}"
        if EARLIEST_MONTH <= ym <= LATEST_MONTH:
            months.append(ym)
    return sorted(months)


def seed_history(store, today: datetime | None = None) -> None:
    """지난 달 급여를 계산·확정하고 샘플 직원 계약서를 만들어 둔다 (방문자가 처음부터 채워진 장부를 보게)."""
    from app.api_erp import contract_args  # api_erp가 저장소를 쓰므로 순환 import를 피해 함수 안에서 부른다
    from app.payroll_service import calculate_month, finalize_month
    from app.tools.contract import generate_employment_contract

    for ym in history_months(today):
        if calculate_month(store, ym)["rows"]:
            finalize_month(store, ym)
    business = store.get_business()
    for employee in store.list_employees():
        if employee["name"] in CONTRACT_SEED_NAMES:
            args = contract_args(employee, business)
            result = generate_employment_contract(**args)
            store.add_contract(employee["id"], args, result.summary, result.contract_markdown, now_kst())


def seed_store(store) -> None:
    """새 데모 세션을 시드로 채운다. 급여·계약서 기록은 실패해도 세션은 열리게 한다."""
    now = now_kst()
    store.put_business(seed_business(), now)
    for employee in seed_employees():
        store.add_employee(employee, now)
    try:
        seed_history(store)
    except Exception:  # 기록이 없어도 데모는 쓸 수 있다: 화면을 막지 않고 로그만 남긴다
        log.exception("데모 시드 기록 생성 실패")
