"""공개 데모용 메모리 저장소. 파일을 만들지 않고, sqlite3도 불러오지 않는다.

SqliteStore와 같은 규칙(상한·삭제 보존 확인·확정 충돌·CASCADE)을 코드로 지킨다.
두 구현의 동작이 같은지는 tests/test_store_contract.py가 같은 테스트를 양쪽에 돌려 확인한다.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from app.store import (
    BUSINESS_COLUMNS,
    EMPLOYEE_COLUMNS,
    PAYROLL_AMOUNTS,
    RETENTION_MESSAGE,
    ConflictError,
    LimitError,
    NotFoundError,
    StoreError,
)

DEMO_MAX_CONTRACTS = 20  # 세션당 계약서 수 상한


class MemoryStore:
    def __init__(self, max_employees: int = 10, max_contracts: int = DEMO_MAX_CONTRACTS) -> None:
        self.max_employees = max_employees
        self.max_contracts = max_contracts
        self._lock = threading.RLock()
        self._business: dict | None = None
        self._employees: dict[int, dict] = {}
        self._contracts: dict[int, dict] = {}
        self._payroll: dict[tuple[str, int], dict] = {}
        self._next_employee = 1
        self._next_contract = 1

    def schema_version(self) -> int:
        return 1

    def close(self) -> None:
        return None

    # ---- 사업장 ----
    def get_business(self) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._business)

    def put_business(self, data: dict, now: str) -> dict:
        with self._lock:
            self._business = {**{c: copy.deepcopy(data.get(c)) for c in BUSINESS_COLUMNS}, "updated_at": now}
            if self._business["address"] is None:
                self._business["address"] = ""
            return copy.deepcopy(self._business)

    # ---- 직원 ----
    def list_employees(self) -> list[dict]:
        with self._lock:
            return [copy.deepcopy(self._employees[k]) for k in sorted(self._employees)]

    def get_employee(self, employee_id: int) -> dict:
        with self._lock:
            if employee_id not in self._employees:
                raise NotFoundError("직원을 찾을 수 없습니다.")
            return copy.deepcopy(self._employees[employee_id])

    @staticmethod
    def _employee_record(data: dict) -> dict:
        record = {c: copy.deepcopy(data.get(c)) for c in EMPLOYEE_COLUMNS}
        record["work_days"] = list(record["work_days"] or [])
        record["social_insurance"] = bool(record["social_insurance"])
        return record

    def add_employee(self, data: dict, now: str) -> dict:
        with self._lock:
            if len(self._employees) >= self.max_employees:
                raise LimitError(f"직원은 최대 {self.max_employees}명까지 등록할 수 있습니다.")
            new_id = self._next_employee
            self._next_employee += 1
            self._employees[new_id] = {"id": new_id, **self._employee_record(data), "created_at": now, "updated_at": now}
            return self.get_employee(new_id)

    def update_employee(self, employee_id: int, data: dict, now: str) -> dict:
        with self._lock:
            old = self._employees.get(employee_id)
            if old is None:
                raise NotFoundError("직원을 찾을 수 없습니다.")
            self._employees[employee_id] = {
                "id": employee_id, **self._employee_record(data), "created_at": old["created_at"], "updated_at": now,
            }
            return self.get_employee(employee_id)

    def delete_employee(self, employee_id: int, force: bool = False) -> None:
        with self._lock:
            if employee_id not in self._employees:
                raise NotFoundError("직원을 찾을 수 없습니다.")
            kept = any(k[1] == employee_id and r["status"] == "finalized" for k, r in self._payroll.items()) or any(
                c["employee_id"] == employee_id for c in self._contracts.values()
            )
            if kept and not force:
                raise ConflictError(RETENTION_MESSAGE)
            del self._employees[employee_id]
            self._contracts = {k: c for k, c in self._contracts.items() if c["employee_id"] != employee_id}
            self._payroll = {k: r for k, r in self._payroll.items() if k[1] != employee_id}

    # ---- 급여대장 ----
    def month_status(self, year_month: str) -> str:
        with self._lock:
            statuses = {r["status"] for (ym, _), r in self._payroll.items() if ym == year_month}
        return "finalized" if "finalized" in statuses else "draft" if statuses else "none"

    def get_payroll(self, year_month: str) -> list[dict]:
        with self._lock:
            return [copy.deepcopy(self._payroll[k]) for k in sorted(k for k in self._payroll if k[0] == year_month)]

    def replace_draft_payroll(self, year_month: str, rows: list[dict]) -> None:
        with self._lock:
            if self.month_status(year_month) == "finalized":
                raise ConflictError(f"{year_month}은 이미 확정되어 다시 계산하지 않습니다.")
            for row in rows:  # 직원 FK 확인을 먼저 끝내고 교체한다 (도중 실패 시 일부만 바뀌지 않게)
                if row["employee_id"] not in self._employees:
                    raise NotFoundError("직원을 찾을 수 없습니다.")
            self._payroll = {k: r for k, r in self._payroll.items() if k[0] != year_month}
            for row in rows:
                record = {
                    "year_month": year_month, "employee_id": row["employee_id"], "status": "draft",
                    **{k: int(row[k]) for k in PAYROLL_AMOUNTS}, "tax_year": int(row["tax_year"]),
                    "table_effective_from": row["table_effective_from"], "basis": copy.deepcopy(row["basis"]),
                    "insurance": copy.deepcopy(row["insurance"]), "notes": list(row["notes"]),
                    "calculated_at": row["calculated_at"], "finalized_at": None,
                }
                self._payroll[(year_month, row["employee_id"])] = record

    def finalize_payroll(self, year_month: str, now: str, verify: Callable[[], None] | None = None) -> int:
        with self._lock:
            status = self.month_status(year_month)
            if status == "finalized":
                raise ConflictError(f"{year_month}은 이미 확정되었습니다.")
            if status == "none":
                raise NotFoundError(f"{year_month} 급여를 먼저 계산하세요.")
            if verify is not None:
                verify()
            count = 0
            for (ym, _), r in self._payroll.items():
                if ym == year_month and r["status"] == "draft":
                    r["status"], r["finalized_at"] = "finalized", now
                    count += 1
            return count

    # ---- 계약서 ----
    def add_contract(self, employee_id: int, input_args: dict, summary: dict, markdown: str, now: str) -> dict:
        with self._lock:
            if employee_id not in self._employees:
                raise NotFoundError("직원을 찾을 수 없습니다.")
            if len(self._contracts) >= self.max_contracts:
                raise LimitError(f"계약서는 최대 {self.max_contracts}개까지 저장할 수 있습니다.")
            new_id = self._next_contract
            self._next_contract += 1
            self._contracts[new_id] = {
                "id": new_id, "employee_id": employee_id, "created_at": now,
                "input": copy.deepcopy(input_args), "summary": copy.deepcopy(summary), "contract_markdown": markdown,
            }
            return self.get_contract(new_id)

    def list_contracts(self, employee_id: int | None = None) -> list[dict]:
        with self._lock:
            return [
                {"id": c["id"], "employee_id": c["employee_id"], "created_at": c["created_at"],
                 "contract_type": c["input"].get("contract_type") or "permanent"}
                for k, c in sorted(self._contracts.items())
                if employee_id is None or c["employee_id"] == employee_id
            ]

    def get_contract(self, contract_id: int) -> dict:
        with self._lock:
            if contract_id not in self._contracts:
                raise NotFoundError("계약서를 찾을 수 없습니다.")
            return copy.deepcopy(self._contracts[contract_id])

    def delete_contract(self, contract_id: int) -> None:
        with self._lock:
            if self._contracts.pop(contract_id, None) is None:
                raise NotFoundError("계약서를 찾을 수 없습니다.")


class DemoBusyError(StoreError):
    """데모 세션이 꽉 찼고 모두 최근에 쓰여 새 세션을 만들 수 없음 (API 503)."""


class DemoRateError(StoreError):
    """한 방문자가 짧은 시간에 새 세션을 너무 많이 만듦 (API 429)."""


BUSY_MESSAGE = "데모가 붐비고 있습니다. 잠시 뒤 다시 시도해 주세요."
RATE_MESSAGE = "짧은 시간에 데모 세션을 너무 많이 만들었습니다. 잠시 뒤 다시 시도해 주세요."
MAX_TRACKED_CLIENTS = 1_000  # 새 세션 카운터에 기억하는 방문자 수 상한
_HOUR = 3600.0


class DemoSessions:
    """데모 세션 id → 세션 전용 MemoryStore.

    - 모르는 id는 새 세션을 만들어 시드로 채운다 (시드는 매번 새로 만든 복사본).
    - 마지막 요청 뒤 ttl_s가 지나면 폐기한다.
    - 폭주 방어 (명세 2026-12-17-erp-ui A3):
      1. 꽉 찼을 때 가장 오래 쓰지 않은 세션도 min_idle_s 안에 쓰였으면 밀어내지 않고 새 세션을 거절 (DemoBusyError)
      2. 같은 방문자(client)가 1시간에 new_per_client_hour개를 넘겨 새 세션을 만들면 거절 (DemoRateError)
      이미 있는 세션의 요청은 어느 제한에도 걸리지 않는다.
    """

    def __init__(
        self,
        max_sessions: int,
        ttl_s: float,
        max_employees: int,
        seed: Callable[[MemoryStore], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        min_idle_s: float = 0,
        new_per_client_hour: int | None = None,
    ) -> None:
        self.max_sessions = max_sessions
        self.ttl_s = ttl_s
        self.max_employees = max_employees
        self.min_idle_s = min_idle_s
        self.new_per_client_hour = new_per_client_hour
        self._seed = seed
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, tuple[MemoryStore, float]] = OrderedDict()
        self._created: OrderedDict[str, list[float]] = OrderedDict()  # 방문자 → 새 세션을 만든 시각들

    def __len__(self) -> int:
        return len(self._sessions)

    def _allow_new(self, client: str, now: float) -> bool:
        if self.new_per_client_hour is None:
            return True
        for key in [k for k, times in self._created.items() if not times or now - times[-1] > _HOUR]:
            del self._created[key]
        recent = [t for t in self._created.get(client, []) if now - t <= _HOUR]
        return len(recent) < self.new_per_client_hour

    def _note_new(self, client: str, now: float) -> None:
        if self.new_per_client_hour is None:
            return
        times = [t for t in self._created.pop(client, []) if now - t <= _HOUR]
        self._created[client] = [*times, now]
        while len(self._created) > MAX_TRACKED_CLIENTS:
            self._created.popitem(last=False)

    def get(self, session_id: str, client: str | None = None) -> tuple[MemoryStore, bool]:
        """(세션 저장소, 방금 새로 만들었는지)."""
        with self._lock:
            now = self._clock()
            for sid in [s for s, (_, last) in self._sessions.items() if now - last > self.ttl_s]:
                del self._sessions[sid]
            if session_id in self._sessions:
                store, created = self._sessions.pop(session_id)[0], False
            else:
                who = client or "unknown"
                if not self._allow_new(who, now):
                    raise DemoRateError(RATE_MESSAGE)
                if len(self._sessions) >= self.max_sessions:
                    _, oldest_last = next(iter(self._sessions.values()))
                    if now - oldest_last < self.min_idle_s:
                        raise DemoBusyError(BUSY_MESSAGE)
                    while len(self._sessions) >= self.max_sessions:
                        self._sessions.popitem(last=False)
                store, created = MemoryStore(max_employees=self.max_employees), True
                if self._seed is not None:
                    self._seed(store)
                self._note_new(who, now)
            self._sessions[session_id] = (store, now)  # 맨 뒤 = 가장 최근에 쓴 세션
            return store, created
