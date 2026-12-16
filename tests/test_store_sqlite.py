"""SqliteStore 전용: 파일 권한, 스키마 버전·마이그레이션, 식별번호 열 없음, FK, secure_delete (명세 2026-12-17)."""
import os
import sqlite3
import stat

import pytest

from app.store.models import EmployeeIn
from app.store.sqlite_store import MIGRATIONS, SqliteStore
from tests.conftest import employee_body

NOW = "2026-12-17T09:00:00+09:00"


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_new_db_permissions(tmp_path):
    path = tmp_path / "data" / "business.db"
    s = SqliteStore(path)
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    s.close()


def test_existing_644_is_fixed(tmp_path):
    path = tmp_path / "business.db"
    SqliteStore(path).close()
    os.chmod(path, 0o644)
    SqliteStore(path).close()
    assert _mode(path) == 0o600


def test_journal_has_no_group_or_other_bits(tmp_path, monkeypatch):
    path = tmp_path / "business.db"
    s = SqliteStore(path)
    seen: list[int] = []
    real_tx = s._tx

    from contextlib import contextmanager

    @contextmanager
    def spy():
        with real_tx() as conn:
            yield conn
            journal = path.with_name(path.name + "-journal")
            if journal.exists():
                seen.append(_mode(journal))

    monkeypatch.setattr(s, "_tx", spy)
    s.add_employee(EmployeeIn(**employee_body()).model_dump(), NOW)
    s.close()
    assert seen, "트랜잭션 중 저널 파일이 생기지 않았습니다"
    assert all(m & 0o077 == 0 for m in seen)
    assert not path.with_name(path.name + "-wal").exists()


def test_pragmas_and_version(tmp_path):
    s = SqliteStore(tmp_path / "business.db")
    assert s.schema_version() == 1 == len(MIGRATIONS)
    assert s._query("PRAGMA foreign_keys")[0][0] == 1
    assert s._query("PRAGMA secure_delete")[0][0] == 1
    s.close()


def test_no_identifier_columns(tmp_path):
    s = SqliteStore(tmp_path / "business.db")
    tables = [r[0] for r in s._query("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    assert set(tables) == {"business_profile", "employees", "contracts", "payroll_runs"}
    for table in tables:
        for col in s._query(f"PRAGMA table_info({table})"):
            assert not any(word in col["name"] for word in ("resident", "ssn", "account", "bank", "rrn")), col["name"]
    s.close()


def test_migration_applies_in_order_with_backup(tmp_path):
    path = tmp_path / "business.db"
    SqliteStore(path).close()
    v2 = (*MIGRATIONS, "ALTER TABLE employees ADD COLUMN memo TEXT", "CREATE TABLE extra (id INTEGER)")
    s = SqliteStore(path, migrations=v2)
    assert s.schema_version() == 3
    cols = {c["name"] for c in s._query("PRAGMA table_info(employees)")}
    assert "memo" in cols
    backup = path.with_name("business.db.bak-v1")
    assert backup.exists() and _mode(backup) == 0o600
    s.close()


def test_failed_migration_rolls_back(tmp_path):
    path = tmp_path / "business.db"
    SqliteStore(path).close()
    broken = (*MIGRATIONS, "ALTER TABLE employees ADD COLUMN memo TEXT; THIS IS NOT SQL")
    with pytest.raises(RuntimeError, match="v1"):
        SqliteStore(path, migrations=broken)
    s = SqliteStore(path)
    assert s.schema_version() == 1
    assert "memo" not in {c["name"] for c in s._query("PRAGMA table_info(employees)")}
    s.close()


def test_newer_db_refused(tmp_path):
    path = tmp_path / "business.db"
    s = SqliteStore(path)
    s._conn.execute("PRAGMA user_version = 9")
    s.close()
    with pytest.raises(RuntimeError, match="v9"):
        SqliteStore(path)


def test_amounts_and_dates_stored_as_int_and_iso(tmp_path):
    s = SqliteStore(tmp_path / "business.db")
    s.add_employee(EmployeeIn(**employee_body()).model_dump(), NOW)
    row = s._query("SELECT typeof(wage_amount), hire_date FROM employees")[0]
    assert row[0] == "integer" and row[1] == "2026-03-02"
    s.close()


def test_delete_leaves_no_trace(tmp_path):
    path = tmp_path / "business.db"
    s = SqliteStore(path)
    name = "삭제될이름가나다"
    s.add_employee(EmployeeIn(**employee_body(name=name)).model_dump(), NOW)
    s.add_contract(1, {"employee_name": name}, {"name": name}, f"# {name} 계약서", NOW)
    s.delete_employee(1, force=True)
    s.close()
    conn = sqlite3.connect(path)
    for table in ("employees", "contracts", "payroll_runs"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    conn.close()
    assert name.encode() not in path.read_bytes()
