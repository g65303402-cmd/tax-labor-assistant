"""SqliteStore와 MemoryStore에 같은 테스트를 돌려 동작이 같은지 확인한다 (명세 2026-12-17 "스키마·저장소")."""
import pytest

from app.store import ConflictError, LimitError, NotFoundError
from app.store.memory_store import MemoryStore
from app.store.models import BusinessIn, EmployeeIn
from app.store.sqlite_store import SqliteStore
from tests.conftest import BUSINESS_BODY, employee_body

NOW = "2026-12-17T09:00:00+09:00"


@pytest.fixture(params=["sqlite", "memory"])
def store(request, tmp_path):
    s = SqliteStore(tmp_path / "db" / "business.db", max_employees=3) if request.param == "sqlite" else MemoryStore(max_employees=3)
    yield s
    s.close()


def _emp(**kw) -> dict:
    return EmployeeIn(**employee_body(**kw)).model_dump()


def _row(employee_id: int, gross: int = 1000) -> dict:
    return {
        "employee_id": employee_id, "gross_pay": gross, "nontaxable": 0, "insurance_employee": 10, "income_tax": 20,
        "local_income_tax": 2, "total_deduction": 32, "net_pay": gross - 32, "employer_insurance": 11,
        "tax_year": 2026, "table_effective_from": "2026-03-01", "basis": {"x": 1}, "insurance": {"pension": 10},
        "notes": ["n"], "calculated_at": NOW,
    }


def test_business(store):
    assert store.get_business() is None
    saved = store.put_business(BusinessIn(**BUSINESS_BODY).model_dump(), NOW)
    assert saved["name"] == "테스트상회" and saved["updated_at"] == NOW
    assert store.get_business() == saved


def test_employee_crud_and_copy(store):
    e = store.add_employee(_emp(), NOW)
    assert e["id"] == 1 and e["work_days"] == ["월", "화", "수", "목", "금"] and e["social_insurance"] is True
    e["name"] = "바뀜"
    e["work_days"].append("토")
    assert store.get_employee(1)["name"] == "테스트홍길동"  # 돌려준 값을 고쳐도 저장값은 그대로
    assert store.get_employee(1)["work_days"] == ["월", "화", "수", "목", "금"]
    updated = store.update_employee(1, _emp(wage_amount=3_000_000), "later")
    assert updated["wage_amount"] == 3_000_000 and updated["created_at"] == NOW and updated["updated_at"] == "later"
    with pytest.raises(NotFoundError):
        store.update_employee(9, _emp(), NOW)
    with pytest.raises(NotFoundError):
        store.get_employee(9)
    assert [x["id"] for x in store.list_employees()] == [1]


def test_employee_limit(store):
    for _ in range(3):
        store.add_employee(_emp(), NOW)
    with pytest.raises(LimitError):
        store.add_employee(_emp(), NOW)
    assert len(store.list_employees()) == 3


def test_payroll_replace_and_finalize(store):
    store.add_employee(_emp(), NOW)
    store.add_employee(_emp(), NOW)
    assert store.month_status("2026-04") == "none"
    with pytest.raises(NotFoundError):
        store.finalize_payroll("2026-04", NOW)
    store.replace_draft_payroll("2026-04", [_row(1), _row(2)])
    store.replace_draft_payroll("2026-04", [_row(1, 2000), _row(2, 2000)])
    rows = store.get_payroll("2026-04")
    assert len(rows) == 2 and {r["gross_pay"] for r in rows} == {2000} and rows[0]["status"] == "draft"
    assert rows[0]["basis"] == {"x": 1} and rows[0]["insurance"] == {"pension": 10} and rows[0]["notes"] == ["n"]
    assert store.finalize_payroll("2026-04", "fin") == 2
    assert store.month_status("2026-04") == "finalized"
    assert {r["finalized_at"] for r in store.get_payroll("2026-04")} == {"fin"}
    with pytest.raises(ConflictError):
        store.finalize_payroll("2026-04", NOW)
    with pytest.raises(ConflictError):
        store.replace_draft_payroll("2026-04", [_row(1)])
    assert store.get_payroll("2026-04")[0]["gross_pay"] == 2000


def test_contracts_and_cascade(store):
    store.add_employee(_emp(), NOW)
    store.add_employee(_emp(name="둘째"), NOW)
    c = store.add_contract(1, {"contract_type": "fixed_term"}, {"s": 1}, "# 계약서 테스트홍길동", NOW)
    store.add_contract(2, {}, {}, "# 둘째", NOW)
    assert c["id"] == 1 and c["contract_markdown"] == "# 계약서 테스트홍길동" and c["input"] == {"contract_type": "fixed_term"}
    assert [x["contract_type"] for x in store.list_contracts()] == ["fixed_term", "permanent"]
    assert [x["id"] for x in store.list_contracts(2)] == [2]
    with pytest.raises(NotFoundError):
        store.add_contract(9, {}, {}, "", NOW)
    with pytest.raises(ConflictError):
        store.delete_employee(1)
    store.replace_draft_payroll("2026-04", [_row(1), _row(2)])
    store.delete_employee(1, force=True)
    assert [x["id"] for x in store.list_contracts()] == [2]
    assert [r["employee_id"] for r in store.get_payroll("2026-04")] == [2]
    store.delete_contract(2)
    with pytest.raises(NotFoundError):
        store.delete_contract(2)
    with pytest.raises(NotFoundError):
        store.get_contract(2)
    store.delete_employee(2)  # draft만 있으면 바로 삭제
    assert store.get_payroll("2026-04") == []
    with pytest.raises(NotFoundError):
        store.delete_employee(2)


def test_finalized_payroll_blocks_delete(store):
    store.add_employee(_emp(), NOW)
    store.replace_draft_payroll("2026-04", [_row(1)])
    store.finalize_payroll("2026-04", NOW)
    with pytest.raises(ConflictError, match="3년"):
        store.delete_employee(1)
    store.delete_employee(1, force=True)
    assert store.get_payroll("2026-04") == []


def test_schema_version(store):
    assert store.schema_version() == 1


def test_finalize_verify_runs_inside_and_can_block(store):
    store.add_employee(_emp(), NOW)
    store.replace_draft_payroll("2026-04", [_row(1)])

    def stale() -> None:
        assert store.list_employees()  # 같은 잠금 안에서 읽기가 막히지 않는다
        raise ConflictError("stale")

    with pytest.raises(ConflictError, match="stale"):
        store.finalize_payroll("2026-04", NOW, stale)
    assert store.month_status("2026-04") == "draft"
    assert store.finalize_payroll("2026-04", NOW, lambda: None) == 1
