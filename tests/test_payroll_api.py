"""급여대장 API: 도구 직접 호출과의 일치, 재직 판정, 재계산, 확정·stale, D9 (명세 2026-12-17 "급여")."""
import pytest

from app import payroll_service
from app.tools.business_tax import freelancer_withholding
from app.tools.payroll import monthly_standard_hours
from app.tools.withholding import net_pay
from tests.conftest import BUSINESS_BODY, employee_body

HOURLY = {"wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0, "dependents": 1, "children": 0}
FREELANCER = {"employment_type": "freelancer", "wage_amount": 1_500_000, "nontaxable": 0, "dependents": 1, "children": 0, "pay_day": 25}


@pytest.fixture
def client(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    return erp_client


def _row(body, employee_id=1):
    return next(r for r in body["rows"] if r["employee_id"] == employee_id)


def test_monthly_matches_net_pay(client):
    client.post("/employees", json=employee_body())
    r = client.post("/payroll/2026-04/calculate")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "draft" and body["tax_year"] == 2026 and body["table_effective_from"] == "2026-03-01"
    row = _row(body)
    tool = net_pay(monthly_wage=2_800_000, nontaxable=200_000, dependents=3, children=1, company_size="under_150")
    assert row["gross_pay"] == 2_800_000
    assert row["income_tax"] == tool.income_tax and row["local_income_tax"] == tool.local_income_tax
    assert row["insurance_employee"] == tool.insurance_employee["total"]
    assert row["net_pay"] == tool.net_pay and row["employer_insurance"] == tool.employer_insurance_total
    assert set(row["insurance_detail"]) == set(tool.insurance_employee) - {"total"}
    assert body["totals"]["labor_cost"] == row["gross_pay"] + row["employer_insurance"]


@pytest.mark.parametrize("weekly", [40, 14, 20])
def test_hourly_matches_net_pay(client, weekly):
    client.post("/employees", json=employee_body(**HOURLY, weekly_hours=weekly, work_days=[], start_time=..., end_time=...))
    row = _row(client.post("/payroll/2026-04/calculate").json())
    gross = 11_000 * monthly_standard_hours(weekly)
    if weekly == 40:
        assert gross == 11_000 * 209
    tool = net_pay(monthly_wage=gross, nontaxable=0, dependents=1, children=0)
    assert row["gross_pay"] == gross and row["nontaxable"] == 0
    assert (row["income_tax"], row["local_income_tax"], row["net_pay"], row["insurance_employee"]) == (
        tool.income_tax, tool.local_income_tax, tool.net_pay, tool.insurance_employee["total"])


def test_freelancer_matches_tool(client):
    client.post("/employees", json=employee_body(**FREELANCER))
    row = _row(client.post("/payroll/2026-04/calculate").json())
    tool = freelancer_withholding(payment=1_500_000, pay_date="2026-04-25")
    assert (row["income_tax"], row["local_income_tax"], row["net_pay"], row["total_deduction"]) == (
        tool.income_tax, tool.local_income_tax, tool.net_payment, tool.total_withholding)
    assert row["insurance_employee"] == 0 and row["employer_insurance"] == 0


def test_no_social_insurance(client):
    client.post("/employees", json=employee_body(social_insurance=False))
    row = _row(client.post("/payroll/2026-04/calculate").json())
    tool = net_pay(monthly_wage=2_800_000, nontaxable=200_000, dependents=3, children=1)
    assert row["insurance_employee"] == 0 and row["employer_insurance"] == 0
    assert row["income_tax"] == tool.income_tax
    assert row["net_pay"] == 2_800_000 - tool.income_tax - tool.local_income_tax
    assert any("4대보험 미가입" in n for n in row["notes"])


@pytest.mark.parametrize("ym", ["2026-02", "2027-01", "2026-13", "2026-3", "abc"])
def test_month_out_of_range(client, ym):
    client.post("/employees", json=employee_body())
    assert client.post(f"/payroll/{ym}/calculate").status_code == 400
    assert client.get(f"/payroll/{ym}").status_code == 400


def test_month_edges_ok(client):
    client.post("/employees", json=employee_body())
    assert client.post("/payroll/2026-03/calculate").status_code == 200
    assert client.post("/payroll/2026-12/calculate").status_code == 200


def test_no_employees(client):
    r = client.post("/payroll/2026-04/calculate")
    assert r.status_code == 400 and "직원" in r.json()["error"]


def test_employment_boundaries(client):
    client.post("/employees", json=employee_body(hire_date="2026-03-31"))  # 1
    client.post("/employees", json=employee_body(hire_date="2026-04-01"))  # 2
    client.post("/employees", json=employee_body(hire_date="2026-03-02", termination_date="2026-03-02"))  # 3
    march = client.post("/payroll/2026-03/calculate").json()
    assert {r["employee_id"] for r in march["rows"]} == {1, 3}
    assert {"employee_id": 2, "reason": "입사 전"} in march["skipped"]
    assert any("일할 계산을 하지 않고" in n for n in _row(march, 1)["notes"])
    assert _row(march, 1)["gross_pay"] == 2_800_000
    assert any("퇴사월" in n for n in _row(march, 3)["notes"])
    april = client.post("/payroll/2026-04/calculate").json()
    assert {"employee_id": 3, "reason": "퇴사 후"} in april["skipped"]
    assert "employee_name" not in str(april["skipped"])


def test_one_error_does_not_block_others(client, monkeypatch):
    client.post("/employees", json=employee_body())
    client.post("/employees", json=employee_body(name="둘째"))
    real = payroll_service.net_pay

    def flaky(**kw):
        if kw["dependents"] == 1:
            raise ValueError("boom")
        return real(**kw)

    client.put("/employees/2", json=employee_body(name="둘째", dependents=1, children=0))
    monkeypatch.setattr(payroll_service, "net_pay", flaky)
    body = client.post("/payroll/2026-04/calculate").json()
    assert [r["employee_id"] for r in body["rows"]] == [1]
    assert {"employee_id": 2, "reason": "계산 오류"} in body["skipped"]


def test_recalculate_replaces_draft(client):
    client.post("/employees", json=employee_body())
    client.post("/payroll/2026-04/calculate")
    client.put("/employees/1", json=employee_body(wage_amount=3_000_000))
    body = client.post("/payroll/2026-04/calculate").json()
    assert len(body["rows"]) == 1 and body["rows"][0]["gross_pay"] == 3_000_000


def test_finalize_flow_and_d9(client, monkeypatch):
    client.post("/employees", json=employee_body())
    assert client.post("/payroll/2026-04/finalize", json={}).status_code == 422
    assert client.post("/payroll/2026-04/finalize", json={"confirm": False}).status_code == 422
    assert client.post("/payroll/2026-04/finalize", json={"confirm": True}).status_code == 400  # 계산 전
    client.post("/payroll/2026-04/calculate")
    client.put("/employees/1", json=employee_body(wage_amount=3_000_000))
    r = client.post("/payroll/2026-04/finalize", json={"confirm": True})
    assert r.status_code == 409 and r.json()["error"] == payroll_service.STALE_MESSAGE
    before = client.post("/payroll/2026-04/calculate").json()
    r = client.post("/payroll/2026-04/finalize", json={"confirm": True})
    assert r.status_code == 200 and r.json()["row_count"] == 1 and r.json()["status"] == "finalized"
    assert client.post("/payroll/2026-04/finalize", json={"confirm": True}).status_code == 409
    assert client.post("/payroll/2026-04/calculate").status_code == 409

    # 직원 값·요율을 바꿔도 확정 행은 그대로이고 GET은 도구를 부르지 않는다
    client.put("/employees/1", json=employee_body(wage_amount=5_000_000, dependents=1, children=0))

    def boom(**_kw):
        raise AssertionError("확정 달 조회에서 도구를 불렀습니다")

    monkeypatch.setattr(payroll_service, "net_pay", boom)
    monkeypatch.setattr(payroll_service, "freelancer_withholding", boom)
    after = client.get("/payroll/2026-04").json()
    assert after["status"] == "finalized" and after["tax_year"] == 2026 and after["table_effective_from"] == "2026-03-01"
    keys = ("gross_pay", "income_tax", "local_income_tax", "net_pay", "insurance_employee", "employer_insurance")
    assert {k: after["rows"][0][k] for k in keys} == {k: before["rows"][0][k] for k in keys}
    assert after["totals"] == {k: v for k, v in before["totals"].items()}


def test_finalized_month_survives_rate_change(client, monkeypatch):
    client.post("/employees", json=employee_body())
    client.post("/payroll/2026-04/calculate")
    client.post("/payroll/2026-04/finalize", json={"confirm": True})
    saved = client.get("/payroll/2026-04").json()
    import dataclasses

    from app.tools import tax_rates

    monkeypatch.setattr(payroll_service, "TAX_RATES", dataclasses.replace(tax_rates.CURRENT, year=2099, wage_table_effective_from="2099-01-01"))
    assert client.get("/payroll/2026-04").json() == saved
    assert client.post("/payroll/2026-04/calculate").status_code == 409


def test_other_months_still_work_after_finalize(client):
    client.post("/employees", json=employee_body())
    client.post("/payroll/2026-04/calculate")
    client.post("/payroll/2026-04/finalize", json={"confirm": True})
    assert client.post("/payroll/2026-05/calculate").status_code == 200


def test_stale_when_target_set_changes(client):
    client.post("/employees", json=employee_body())
    client.post("/payroll/2026-04/calculate")
    client.post("/employees", json=employee_body(name="새직원"))
    assert client.post("/payroll/2026-04/finalize", json={"confirm": True}).status_code == 409


def test_get_empty_month(client):
    assert client.get("/payroll/2026-05").json() == {
        "year_month": "2026-05", "status": "none", "tax_year": None, "basis_label": None,
        "table_effective_from": None, "rows": [], "totals": None,
    }


def test_delete_rules(client):
    client.post("/employees", json=employee_body())  # 1: 확정 급여
    client.post("/employees", json=employee_body(name="둘째", hire_date="2026-05-01"))  # 2: 5월 draft만
    client.post("/payroll/2026-04/calculate")
    client.post("/payroll/2026-04/finalize", json={"confirm": True})
    client.post("/payroll/2026-05/calculate")
    r = client.delete("/employees/1")
    assert r.status_code == 409 and "3년" in r.json()["error"]
    assert client.delete("/employees/2").status_code == 204
    assert client.delete("/employees/1?force=true").status_code == 204
    assert client.get("/payroll/2026-04").json()["rows"] == []
