"""공개 데모 시드: 모두 가상 데이터 (실제 인물·사업장 아님). 이름 앞에 '샘플'을 붙여 표시한다.

seed_store()는 부를 때마다 새 dict를 만들어 넣으므로 세션끼리 객체를 공유하지 않는다.
"""
from __future__ import annotations

from app.store import now_kst
from app.store.models import BusinessIn, EmployeeIn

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


def seed_store(store) -> None:
    """새 데모 세션을 시드로 채운다."""
    now = now_kst()
    store.put_business(seed_business(), now)
    for employee in seed_employees():
        store.add_employee(employee, now)
