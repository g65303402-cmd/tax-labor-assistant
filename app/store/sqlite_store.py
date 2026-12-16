"""로컬 저장소: SQLite 파일 하나 (storage/business.db).

- 파일 권한 600, 폴더 700. 파일은 connect 전에 600으로 먼저 만든다 (기본 umask로 잠시 644가 되는 구간을 없앰).
  롤백 저널(-journal)은 SQLite가 DB 파일 권한을 따라 만든다. WAL은 쓰지 않는다 (-wal·-shm 파일이 생기지 않게).
- PRAGMA secure_delete=ON: 지운 행의 내용이 빈 페이지에 남지 않게 0으로 덮는다.
- PRAGMA user_version = 스키마 버전. 낮으면 백업(.bak-v<n>, 600) 후 순서대로 올리고, 높으면 열지 않는다.
- 로그에는 경로·버전·예외 이름만 쓴다 (이름·금액 없음).
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.store import (
    BUSINESS_COLUMNS,
    EMPLOYEE_COLUMNS,
    PAYROLL_AMOUNTS,
    RETENTION_MESSAGE,
    ConflictError,
    LimitError,
    NotFoundError,
)

log = logging.getLogger(__name__)

SCHEMA_V1 = """
CREATE TABLE business_profile (
  id             INTEGER PRIMARY KEY CHECK (id = 1),
  name           TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 50),
  address        TEXT NOT NULL DEFAULT '' CHECK (length(address) <= 100),
  employee_count INTEGER NOT NULL CHECK (employee_count BETWEEN 0 AND 100000),
  tax_type       TEXT NOT NULL CHECK (tax_type IN ('general','simplified')),
  industry       TEXT,
  company_size   TEXT NOT NULL DEFAULT 'under_150'
                 CHECK (company_size IN ('under_150','150_plus_priority','150_to_999','1000_plus_or_public')),
  updated_at     TEXT NOT NULL
);
CREATE TABLE employees (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  name             TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 30),
  employment_type  TEXT NOT NULL CHECK (employment_type IN ('employee','part_time','freelancer')),
  hire_date        TEXT NOT NULL,
  termination_date TEXT,
  wage_type        TEXT NOT NULL CHECK (wage_type IN ('monthly','hourly')),
  wage_amount      INTEGER NOT NULL CHECK (wage_amount BETWEEN 1 AND 100000000),
  weekly_hours     REAL CHECK (weekly_hours > 0 AND weekly_hours <= 80),
  work_days        TEXT NOT NULL DEFAULT '[]',
  start_time       TEXT,
  end_time         TEXT,
  break_minutes    INTEGER NOT NULL DEFAULT 0 CHECK (break_minutes BETWEEN 0 AND 1440),
  workplace        TEXT CHECK (length(workplace) <= 100),
  job_description  TEXT CHECK (length(job_description) <= 100),
  pay_day          INTEGER CHECK (pay_day BETWEEN 1 AND 31),
  contract_type    TEXT NOT NULL DEFAULT 'permanent' CHECK (contract_type IN ('permanent','fixed_term')),
  end_date         TEXT,
  weekly_holiday   TEXT CHECK (weekly_holiday IN ('월','화','수','목','금','토','일')),
  pay_method       TEXT NOT NULL DEFAULT '근로자 명의 예금통장에 입금' CHECK (length(pay_method) <= 100),
  social_insurance INTEGER NOT NULL DEFAULT 1 CHECK (social_insurance IN (0,1)),
  dependents       INTEGER NOT NULL DEFAULT 1 CHECK (dependents BETWEEN 1 AND 100),
  children         INTEGER NOT NULL DEFAULT 0 CHECK (children BETWEEN 0 AND 100),
  nontaxable       INTEGER NOT NULL DEFAULT 0 CHECK (nontaxable >= 0),
  created_at       TEXT NOT NULL,
  updated_at       TEXT NOT NULL,
  CHECK (children <= dependents - 1),
  CHECK (nontaxable <= wage_amount OR wage_type = 'hourly')
);
CREATE TABLE contracts (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id  INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  created_at   TEXT NOT NULL,
  input_json   TEXT NOT NULL,
  summary_json TEXT NOT NULL,
  markdown     TEXT NOT NULL
);
CREATE TABLE payroll_runs (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,
  year_month           TEXT NOT NULL CHECK (year_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  employee_id          INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  status               TEXT NOT NULL CHECK (status IN ('draft','finalized')),
  gross_pay            INTEGER NOT NULL,
  nontaxable           INTEGER NOT NULL,
  insurance_employee   INTEGER NOT NULL,
  income_tax           INTEGER NOT NULL,
  local_income_tax     INTEGER NOT NULL,
  total_deduction      INTEGER NOT NULL,
  net_pay              INTEGER NOT NULL,
  employer_insurance   INTEGER NOT NULL,
  tax_year             INTEGER NOT NULL,
  table_effective_from TEXT NOT NULL,
  basis_json           TEXT NOT NULL,
  insurance_json       TEXT NOT NULL,
  notes_json           TEXT NOT NULL,
  calculated_at        TEXT NOT NULL,
  finalized_at         TEXT,
  UNIQUE (year_month, employee_id),
  CHECK ((status = 'finalized') = (finalized_at IS NOT NULL))
);
CREATE INDEX contracts_employee ON contracts(employee_id);
CREATE INDEX payroll_month ON payroll_runs(year_month)
"""
# 인덱스 n의 SQL = 버전 n → n+1. 새 버전은 끝에 덧붙이기만 한다 (이미 배포한 항목은 고치지 않는다)
MIGRATIONS: tuple[str, ...] = (SCHEMA_V1,)
# SQL의 열 이름 목록은 코드 상수(BUSINESS_COLUMNS·EMPLOYEE_COLUMNS)로만 만들고, 사용자 값은 모두 ? 자리표시자로 넘긴다.
# 그래서 f-string 조립에 붙인 nosec B608은 오탐 처리다 (2단계 보안 감사에서 확인).
MAX_CONTRACTS = 5_000  # 로컬 계약서 수 상한 (입력 폭주 방지)


def _statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


def _prepare_file(path: Path) -> None:
    """폴더 700, 파일 600을 connect 전에 맞춘다."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
    if path.stat().st_mode & 0o777 != 0o600:
        os.chmod(path, 0o600)
        log.warning("직원 DB 파일 권한을 600으로 고쳤습니다: %s", path)


def _copy_private(src: Path, dst: Path) -> None:
    """권한 600으로 파일을 복사한다 (마이그레이션 전 백업)."""
    fd = os.open(dst, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
        out.write(inp.read())
    os.chmod(dst, 0o600)


class SqliteStore:
    def __init__(self, path: str | Path, max_employees: int = 500, migrations: tuple[str, ...] = MIGRATIONS) -> None:
        self.path = Path(path)
        self.max_employees = max_employees
        self._migrations = migrations
        self._lock = threading.RLock()
        _prepare_file(self.path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._migrate()

    # ---- 연결·트랜잭션 ----
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """쓰기 트랜잭션. 쓰기는 프로세스 안에서 락으로, 프로세스 사이에서는 BEGIN IMMEDIATE로 직렬화한다."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def schema_version(self) -> int:
        return self._query("PRAGMA user_version")[0][0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _migrate(self) -> None:
        current, target = self.schema_version(), len(self._migrations)
        if current > target:
            self._conn.close()
            raise RuntimeError(f"직원 DB 스키마 버전(v{current})이 이 프로그램(v{target})보다 새롭습니다. 프로그램을 업데이트하세요.")
        if current == target:
            return
        if current > 0:
            _copy_private(self.path, self.path.with_name(f"{self.path.name}.bak-v{current}"))
        for version in range(current, target):
            try:
                with self._tx() as conn:
                    for statement in _statements(self._migrations[version]):
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {version + 1}")
            except sqlite3.Error as e:
                self._conn.close()
                log.error("직원 DB 마이그레이션 실패 v%d→v%d: %s", version, version + 1, type(e).__name__)
                raise RuntimeError(f"직원 DB 스키마를 v{version}에서 v{version + 1}로 올리지 못했습니다.") from e

    # ---- 변환 ----
    @staticmethod
    def _employee(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["work_days"] = json.loads(d["work_days"])
        d["social_insurance"] = bool(d["social_insurance"])
        return d

    @staticmethod
    def _payroll(row: sqlite3.Row) -> dict:
        d = dict(row)
        d.pop("id")
        d["basis"] = json.loads(d.pop("basis_json"))
        d["insurance"] = json.loads(d.pop("insurance_json"))
        d["notes"] = json.loads(d.pop("notes_json"))
        return d

    @staticmethod
    def _employee_values(data: dict) -> tuple:
        values = []
        for col in EMPLOYEE_COLUMNS:
            v = data.get(col)
            if col == "work_days":
                v = json.dumps(v or [], ensure_ascii=False)
            elif col == "social_insurance":
                v = int(bool(v))
            values.append(v)
        return tuple(values)

    # ---- 사업장 ----
    def get_business(self) -> dict | None:
        rows = self._query("SELECT * FROM business_profile WHERE id = 1")
        if not rows:
            return None
        d = dict(rows[0])
        d.pop("id")
        return d

    def put_business(self, data: dict, now: str) -> dict:
        cols = ", ".join(BUSINESS_COLUMNS)
        marks = ", ".join("?" for _ in BUSINESS_COLUMNS)
        with self._tx() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO business_profile (id, {cols}, updated_at) VALUES (1, {marks}, ?)",  # nosec B608
                (*(data.get(c) for c in BUSINESS_COLUMNS), now),
            )
        return self.get_business() or {}

    # ---- 직원 ----
    def list_employees(self) -> list[dict]:
        return [self._employee(r) for r in self._query("SELECT * FROM employees ORDER BY id")]

    def get_employee(self, employee_id: int) -> dict:
        rows = self._query("SELECT * FROM employees WHERE id = ?", (employee_id,))
        if not rows:
            raise NotFoundError("직원을 찾을 수 없습니다.")
        return self._employee(rows[0])

    def add_employee(self, data: dict, now: str) -> dict:
        cols = ", ".join(EMPLOYEE_COLUMNS)
        marks = ", ".join("?" for _ in EMPLOYEE_COLUMNS)
        with self._tx() as conn:
            if conn.execute("SELECT count(*) FROM employees").fetchone()[0] >= self.max_employees:
                raise LimitError(f"직원은 최대 {self.max_employees}명까지 등록할 수 있습니다.")
            cur = conn.execute(
                f"INSERT INTO employees ({cols}, created_at, updated_at) VALUES ({marks}, ?, ?)",  # nosec B608
                (*self._employee_values(data), now, now),
            )
            new_id = cur.lastrowid
        return self.get_employee(new_id)

    def update_employee(self, employee_id: int, data: dict, now: str) -> dict:
        sets = ", ".join(f"{c} = ?" for c in EMPLOYEE_COLUMNS)
        with self._tx() as conn:
            cur = conn.execute(
                f"UPDATE employees SET {sets}, updated_at = ? WHERE id = ?",  # nosec B608
                (*self._employee_values(data), now, employee_id),
            )
            if cur.rowcount == 0:
                raise NotFoundError("직원을 찾을 수 없습니다.")
        return self.get_employee(employee_id)

    def delete_employee(self, employee_id: int, force: bool = False) -> None:
        with self._tx() as conn:
            if not conn.execute("SELECT 1 FROM employees WHERE id = ?", (employee_id,)).fetchone():
                raise NotFoundError("직원을 찾을 수 없습니다.")
            kept = conn.execute(
                "SELECT (SELECT count(*) FROM payroll_runs WHERE employee_id = ? AND status = 'finalized')"
                " + (SELECT count(*) FROM contracts WHERE employee_id = ?)",
                (employee_id, employee_id),
            ).fetchone()[0]
            if kept and not force:
                raise ConflictError(RETENTION_MESSAGE)
            conn.execute("DELETE FROM employees WHERE id = ?", (employee_id,))  # 계약서·급여 행은 CASCADE

    # ---- 급여대장 ----
    def month_status(self, year_month: str) -> str:
        statuses = {r[0] for r in self._query("SELECT DISTINCT status FROM payroll_runs WHERE year_month = ?", (year_month,))}
        return "finalized" if "finalized" in statuses else "draft" if statuses else "none"

    def get_payroll(self, year_month: str) -> list[dict]:
        rows = self._query("SELECT * FROM payroll_runs WHERE year_month = ? ORDER BY employee_id", (year_month,))
        return [self._payroll(r) for r in rows]

    def replace_draft_payroll(self, year_month: str, rows: list[dict]) -> None:
        with self._tx() as conn:
            if conn.execute(
                "SELECT 1 FROM payroll_runs WHERE year_month = ? AND status = 'finalized' LIMIT 1", (year_month,)
            ).fetchone():
                raise ConflictError(f"{year_month}은 이미 확정되어 다시 계산하지 않습니다.")
            conn.execute("DELETE FROM payroll_runs WHERE year_month = ?", (year_month,))
            for row in rows:
                conn.execute(
                    "INSERT INTO payroll_runs (year_month, employee_id, status, gross_pay, nontaxable, insurance_employee,"
                    " income_tax, local_income_tax, total_deduction, net_pay, employer_insurance, tax_year,"
                    " table_effective_from, basis_json, insurance_json, notes_json, calculated_at, finalized_at)"
                    " VALUES (?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        year_month, row["employee_id"], *(int(row[k]) for k in PAYROLL_AMOUNTS), int(row["tax_year"]),
                        row["table_effective_from"], json.dumps(row["basis"], ensure_ascii=False),
                        json.dumps(row["insurance"], ensure_ascii=False), json.dumps(row["notes"], ensure_ascii=False),
                        row["calculated_at"],
                    ),
                )

    def finalize_payroll(self, year_month: str, now: str, verify: Callable[[], None] | None = None) -> int:
        """verify는 같은 트랜잭션 안에서 부른다 (확인과 확정 사이에 직원 정보가 바뀌지 않게)."""
        with self._tx() as conn:
            status = {r[0] for r in conn.execute("SELECT DISTINCT status FROM payroll_runs WHERE year_month = ?", (year_month,))}
            if "finalized" in status:
                raise ConflictError(f"{year_month}은 이미 확정되었습니다.")
            if not status:
                raise NotFoundError(f"{year_month} 급여를 먼저 계산하세요.")
            if verify is not None:
                verify()
            cur = conn.execute(
                "UPDATE payroll_runs SET status = 'finalized', finalized_at = ? WHERE year_month = ? AND status = 'draft'",
                (now, year_month),
            )
            return cur.rowcount

    # ---- 계약서 ----
    def add_contract(self, employee_id: int, input_args: dict, summary: dict, markdown: str, now: str) -> dict:
        with self._tx() as conn:
            if not conn.execute("SELECT 1 FROM employees WHERE id = ?", (employee_id,)).fetchone():
                raise NotFoundError("직원을 찾을 수 없습니다.")
            if conn.execute("SELECT count(*) FROM contracts").fetchone()[0] >= MAX_CONTRACTS:
                raise LimitError(f"계약서는 최대 {MAX_CONTRACTS}개까지 저장할 수 있습니다.")
            cur = conn.execute(
                "INSERT INTO contracts (employee_id, created_at, input_json, summary_json, markdown) VALUES (?, ?, ?, ?, ?)",
                (employee_id, now, json.dumps(input_args, ensure_ascii=False), json.dumps(summary, ensure_ascii=False), markdown),
            )
            new_id = cur.lastrowid
        return self.get_contract(new_id)

    def list_contracts(self, employee_id: int | None = None) -> list[dict]:
        sql = "SELECT id, employee_id, created_at, input_json FROM contracts"
        rows = self._query(sql + " WHERE employee_id = ? ORDER BY id", (employee_id,)) if employee_id is not None else self._query(sql + " ORDER BY id")
        return [
            {"id": r["id"], "employee_id": r["employee_id"], "created_at": r["created_at"],
             "contract_type": json.loads(r["input_json"]).get("contract_type") or "permanent"}
            for r in rows
        ]

    def get_contract(self, contract_id: int) -> dict:
        rows = self._query("SELECT * FROM contracts WHERE id = ?", (contract_id,))
        if not rows:
            raise NotFoundError("계약서를 찾을 수 없습니다.")
        r = rows[0]
        return {
            "id": r["id"], "employee_id": r["employee_id"], "created_at": r["created_at"],
            "input": json.loads(r["input_json"]), "summary": json.loads(r["summary_json"]), "contract_markdown": r["markdown"],
        }

    def delete_contract(self, contract_id: int) -> None:
        with self._tx() as conn:
            if conn.execute("DELETE FROM contracts WHERE id = ?", (contract_id,)).rowcount == 0:
                raise NotFoundError("계약서를 찾을 수 없습니다.")
