"""직원·사업장·계약서·급여대장 저장소 (2단계 데이터 계층, docs/specs/2026-12-17-employee-store.md).

- 로컬: SqliteStore (storage/business.db, 권한 600, 평문. 디스크 보호는 FileVault에 맡김)
- 공개 데모: 세션별 MemoryStore (파일을 만들지 않는다. sqlite3도 불러오지 않는다)

이 패키지는 app.agent·app.llm·openai·langfuse를 불러오지 않는다. 직원 정보가 LLM·관측 기록 경로에 들어가지 않게 하는 구조적 장치다.
저장소가 돌려주는 값은 모두 새로 만든 dict/list라 호출한 쪽이 고쳐도 저장된 값은 바뀌지 않는다.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol

KST = timezone(timedelta(hours=9))

# 3년 보존 의무: 근로기준법 제42조, 같은 법 시행령 제22조 (근로계약서·임금대장)
RETENTION_MESSAGE = (
    "확정된 급여대장이나 저장된 근로계약서가 있습니다. 근로계약서·임금대장은 3년간 보존해야 합니다(근로기준법 제42조). "
    "퇴사 처리(퇴사일 입력)를 권합니다. 그래도 삭제하려면 ?force=true를 붙이세요. 삭제하면 계약서·급여 기록도 함께 지워집니다."
)
EMPLOYEE_COLUMNS = (
    "name", "employment_type", "hire_date", "termination_date", "wage_type", "wage_amount", "weekly_hours",
    "work_days", "start_time", "end_time", "break_minutes", "workplace", "job_description", "pay_day",
    "contract_type", "end_date", "weekly_holiday", "pay_method", "social_insurance", "dependents", "children", "nontaxable",
)
BUSINESS_COLUMNS = ("name", "address", "employee_count", "tax_type", "industry", "company_size")
PAYROLL_AMOUNTS = (
    "gross_pay", "nontaxable", "insurance_employee", "income_tax", "local_income_tax",
    "total_deduction", "net_pay", "employer_insurance",
)


class StoreError(Exception):
    """저장소 오류의 공통 부모. 메시지는 사용자에게 그대로 보여도 되는 고정 문구만 쓴다 (이름·금액 없음)."""


class NotFoundError(StoreError):
    pass


class ConflictError(StoreError):
    pass


class LimitError(StoreError):
    pass


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


class BusinessStore(Protocol):
    """SqliteStore와 MemoryStore가 같은 동작을 하는지는 tests/test_store_contract.py가 같은 테스트로 확인한다."""

    def get_business(self) -> dict | None: ...
    def put_business(self, data: dict, now: str) -> dict: ...
    def list_employees(self) -> list[dict]: ...
    def get_employee(self, employee_id: int) -> dict: ...
    def add_employee(self, data: dict, now: str) -> dict: ...
    def update_employee(self, employee_id: int, data: dict, now: str) -> dict: ...
    def delete_employee(self, employee_id: int, force: bool = False) -> None: ...
    def month_status(self, year_month: str) -> str: ...
    def get_payroll(self, year_month: str) -> list[dict]: ...
    def replace_draft_payroll(self, year_month: str, rows: list[dict]) -> None: ...
    def finalize_payroll(self, year_month: str, now: str, verify: Callable[[], None] | None = None) -> int: ...
    def add_contract(self, employee_id: int, input_args: dict, summary: dict, markdown: str, now: str) -> dict: ...
    def list_contracts(self, employee_id: int | None = None) -> list[dict]: ...
    def get_contract(self, contract_id: int) -> dict: ...
    def delete_contract(self, contract_id: int) -> None: ...
    def schema_version(self) -> int: ...
    def close(self) -> None: ...


# ---- 저장소 고르기 ----
_local_stores: dict[str, BusinessStore] = {}
_demo_sessions = None  # DemoSessions (지연 생성)
_select_lock = threading.Lock()


def get_store(session_id: str | None = None, client: str | None = None) -> BusinessStore:
    """로컬 모드는 경로당 SqliteStore 하나, 데모 모드는 세션별 MemoryStore."""
    return get_store_info(session_id, client)[0]


def get_store_info(session_id: str | None = None, client: str | None = None) -> tuple[BusinessStore, bool]:
    """(저장소, 데모 세션을 방금 새로 만들었는지). 로컬 모드는 항상 False.

    데모 모드에서는 sqlite_store 모듈을 불러오지도 않는다 (DB 파일이 생길 경로 자체를 없앰).
    """
    from app.config import settings

    global _demo_sessions
    if settings.demo_mode:
        from app.store.memory_store import DemoSessions
        from app.store.seed import seed_store

        if session_id is None:
            raise ValueError("데모 모드에는 세션 id가 필요합니다.")
        with _select_lock:
            if _demo_sessions is None:
                _demo_sessions = DemoSessions(
                    max_sessions=settings.demo_max_sessions, ttl_s=settings.demo_session_ttl_s,
                    max_employees=settings.demo_max_employees, seed=seed_store,
                    min_idle_s=settings.demo_session_min_idle_s,
                    new_per_client_hour=settings.demo_new_sessions_per_ip_hour,
                )
            sessions = _demo_sessions
        return sessions.get(session_id, client)

    path = settings.business_db_path
    with _select_lock:
        store = _local_stores.get(path)
        if store is None:
            from app.store.sqlite_store import SqliteStore

            store = SqliteStore(path, max_employees=settings.max_employees)
            _local_stores[path] = store
        return store, False


def reset_stores() -> None:
    """테스트용: 열린 저장소를 닫고 데모 세션을 비운다."""
    global _demo_sessions
    with _select_lock:
        for store in _local_stores.values():
            store.close()
        _local_stores.clear()
        _demo_sessions = None
