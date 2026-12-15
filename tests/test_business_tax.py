"""세무 도구: 프리랜서 3.3%, 부가세, 종합소득세 (명세 docs/specs/2026-12-16-tax-tools-and-erp.md 완료 조건)."""
from datetime import date

import pytest

from app.tools.business_tax import freelancer_withholding, income_tax_estimate, vat_estimate
from app.tools.registry import run_tool
from app.tools.tax_rates import CURRENT

# --- 프리랜서 -----------------------------------------------------------------


def test_freelancer_basic_and_deadline() -> None:
    r = freelancer_withholding(1_000_000, "2026-12-20")
    assert (r.income_tax, r.local_income_tax, r.total_withholding, r.net_payment) == (30_000, 3_000, 33_000, 967_000)
    assert r.filing_deadline == "2027-01-11"  # 1/10 일요일 → 1/11
    assert r.rate_status == "current" and r.basis_label == "2026년 기준"
    assert any("2027년 1월 1일" in n for n in r.notes)


@pytest.mark.parametrize(("payment", "expected"), [(123_456, (3_700, 370, 4_070, 119_386)), (20_000, (600, 60, 660, 19_340)), (0, (0, 0, 0, 0))])
def test_freelancer_rounding(payment: int, expected: tuple[int, int, int, int]) -> None:
    r = freelancer_withholding(payment, "2026-11-01")
    assert (r.income_tax, r.local_income_tax, r.total_withholding, r.net_payment) == expected


@pytest.mark.parametrize("pay_date", ["2027-01-01", "2027-06-30"])
def test_freelancer_2027_is_not_calculated(pay_date: str) -> None:
    r = run_tool("freelancer_withholding", {"payment": 1_000_000, "pay_date": pay_date})
    assert r["rate_status"] == "changed_2027"
    assert r["income_tax"] is r["local_income_tax"] is r["total_withholding"] is r["net_payment"] is None
    assert "2%" in r["warnings"][0] and "2027년 1월 1일" in r["warnings"][0]
    assert "33,000" not in str(r) and "33000" not in str(r)


def test_freelancer_last_day_of_2026_still_calculates() -> None:
    assert freelancer_withholding(1_000_000, "2026-12-31").total_withholding == 33_000


def test_freelancer_no_date_uses_today() -> None:
    r = freelancer_withholding(1_000_000, today=date(2026, 12, 16))
    assert r.pay_date == "2026-12-16" and any("오늘" in n for n in r.notes)


@pytest.mark.parametrize(
    ("signals", "level"),
    [({}, "unknown"), ({"fixed_schedule": False, "fixed_pay": False}, "low"), ({"fixed_schedule": True, "fixed_pay": True}, "medium"),
     ({"fixed_schedule": True, "directed_work": True, "fixed_pay": True}, "high")],
)
def test_worker_risk_levels(signals: dict, level: str) -> None:
    r = freelancer_withholding(500_000, "2026-11-01", **signals)
    assert r.worker_risk.level == level
    assert "법적 판정이 아니며" in r.worker_risk.message


@pytest.mark.parametrize("args", [{"payment": -1}, {"payment": 1000, "pay_date": "2026/12/01"}, {"payment": "1000"}, {"payment": 1000, "fixed_pay": "yes"}])
def test_freelancer_errors(args: dict) -> None:
    assert "error" in run_tool("freelancer_withholding", args)


# --- 부가세 -------------------------------------------------------------------


def test_vat_general() -> None:
    r = vat_estimate("general", 50_000_000, purchases_with_invoice=30_000_000, purchases_include_vat=False, period="2026-2")
    assert (r.output_tax, r.input_tax, r.payable, r.refund) == (5_000_000, 3_000_000, 2_000_000, False)
    assert r.filing_deadline == "2027-01-25"


def test_vat_general_refund_and_vat_included_sales() -> None:
    r = vat_estimate("general", 10_000_000, purchases_with_invoice=30_000_000, purchases_include_vat=False, period="2026-2")
    assert r.refund and r.payable == 0 and r.refund_amount == 2_000_000
    assert vat_estimate("general", 55_000_000, sales_include_vat=True, period="2026-2").output_tax == 5_000_000


def test_vat_simplified_ratios_and_example() -> None:
    expected = {"retail_food": 15, "manufacturing": 20, "lodging": 25, "construction_transport_it_service": 30, "finance_professional_realestate": 40}
    assert {k: int(v * 100) for k, v in CURRENT.value_added_ratios.items()} == expected
    r = vat_estimate("simplified", 60_000_000, purchases_with_invoice=20_000_000, industry="retail_food", period="2026")
    assert r.payable == 800_000 and r.filing_deadline == "2027-01-25"


def test_vat_simplified_exempt_boundary_and_no_refund() -> None:
    assert vat_estimate("simplified", 47_999_999, industry="retail_food").exempt
    assert not vat_estimate("simplified", 48_000_000, industry="retail_food").exempt
    r = vat_estimate("simplified", 50_000_000, purchases_with_invoice=500_000_000, industry="retail_food")
    assert r.payable == 0 and not r.refund
    assert any("일반과세자 대상" in n for n in vat_estimate("simplified", 104_000_000, industry="retail_food").notes)


@pytest.mark.parametrize("args", [{"sales": 1}, {"taxpayer_type": "normal", "sales": 1}, {"taxpayer_type": "simplified", "sales": 1},
                                  {"taxpayer_type": "simplified", "sales": 1, "industry": "cafe"}, {"taxpayer_type": "general", "sales": -5}])
def test_vat_errors(args: dict) -> None:
    assert "error" in run_tool("vat_estimate", args)


# --- 종합소득세 ---------------------------------------------------------------


def test_income_tax_example() -> None:
    r = income_tax_estimate(60_000_000, 25_000_000, prepaid_tax=1_800_000)
    assert (r.taxable_income, r.calculated_tax, r.local_income_tax, r.additional_payment) == (33_500_000, 3_765_000, 376_500, 1_965_000)
    assert r.filing_deadline == "2027-05-31"


@pytest.mark.parametrize(("taxable", "tax"), [(14_000_000, 840_000), (50_000_000, 6_240_000), (88_000_000, 15_360_000), (150_000_000, 37_060_000)])
def test_income_tax_bracket_edges(taxable: int, tax: int) -> None:
    at = income_tax_estimate(taxable + 1_500_000, 0).calculated_tax
    above = income_tax_estimate(taxable + 1_500_001, 0).calculated_tax
    assert at == tax and above >= at


def test_income_tax_loss_and_refund() -> None:
    loss = income_tax_estimate(10_000_000, 20_000_000)
    assert loss.calculated_tax == 0 and "결손금" in loss.notes[0]
    refund = income_tax_estimate(20_000_000, 0, prepaid_tax=5_000_000)
    assert refund.refund_expected > 0 and refund.additional_payment == 0


def test_income_tax_errors() -> None:
    assert "error" in run_tool("income_tax_estimate", {"revenue": -1, "expenses": 0})
    assert "error" in run_tool("income_tax_estimate", {"revenue": 1, "expenses": 0, "dependents": 0})
