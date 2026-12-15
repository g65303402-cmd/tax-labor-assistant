"""월급 원천세·실수령액(net_pay) 테스트.

기대값은 소득세법 시행령 [별표 2] <개정 2026. 2. 27.> 원문 값이다 (명세 docs/specs/2026-12-16-tax-tools-and-erp.md).
"""
import csv
import dataclasses
import itertools

import pytest

from app.tools import withholding as w
from app.tools.payroll import social_insurance
from app.tools.registry import run_tool
from app.tools.tax_rates import CURRENT, TAX_DATA_DIR


def tax(wage: int, dependents: int = 1, children: int = 0, ratio: int = 100) -> tuple[int, int]:
    r = w.net_pay(wage, dependents=dependents, children=children, withholding_ratio=ratio)
    return r.income_tax, r.local_income_tax


# ---- 데이터 파일 ----
def test_csv_shape_and_continuity():
    with (TAX_DATA_DIR / CURRENT.wage_table_file).open(encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header, body = rows[0], rows[1:]
    assert header == ["min_k", "max_k", *[f"fam{i}" for i in range(1, 12)]]
    brackets, top = body[:-1], body[-1]
    assert len(brackets) == 646
    assert all(len(r) == 13 for r in body)
    assert brackets[0][0] == "770" and brackets[-1][1] == "10000"
    assert all(a[1] == b[0] for a, b in itertools.pairwise(brackets))
    assert top[:2] == ["10000", "10000"]


# ---- 공식 대조 값 (명세 1~12번) ----
@pytest.mark.parametrize(
    ("wage", "dependents", "children", "expected"),
    [
        (1_505_000, 1, 0, (8_920, 890)),
        (2_005_000, 1, 0, (19_520, 1_950)),
        (2_505_000, 3, 0, (16_530, 1_650)),
        (3_010_000, 1, 0, (74_350, 7_430)),
        (3_010_000, 4, 2, (0, 0)),  # 26,690 − 45,830 → 음수라 0
        (4_010_000, 2, 0, (167_950, 16_790)),
        (5_010_000, 3, 1, (217_020, 21_700)),  # 237,850 − 20,830
        (6_010_000, 4, 0, (376_970, 37_690)),
        (8_010_000, 1, 0, (959_500, 95_950)),
        (10_000_000, 1, 0, (1_507_400, 150_740)),
        (10_000_000, 2, 0, (1_431_570, 143_150)),
        (10_000_000, 3, 0, (1_200_840, 120_080)),
        (12_000_000, 1, 0, (2_218_400, 221_840)),  # 1,000만원 초과 산식
        (5_850_000, 1, 0, (470_380, 47_030)),  # 표 값 우선 (역산식과 2,500원 다름)
    ],
)
def test_official_values(wage, dependents, children, expected):
    assert tax(wage, dependents, children) == expected


def test_ratio_120():
    # 명세 13번. 적용 순서(표 세액 × 120% 후 10원 미만 버림)는 홈택스 계산기로 아직 확인하지 않았다 → 확인 후 확정
    assert tax(3_010_000, ratio=120) == (89_220, 8_920)


@pytest.mark.parametrize(
    ("wage", "expected"),
    [
        (3_500_000, [127_220, 102_220, 62_460, 49_340, 37_630]),
        (7_000_000, [732_700, 684_290, 557_350, 527_350, 497_350]),
        (9_000_000, [1_191_180, 1_140_360, 984_620, 954_620, 924_620]),
    ],
)
def test_extra_rows_family_1_to_5(wage, expected):
    assert [w.table_tax(wage, d)[0] for d in range(1, 6)] == expected


# ---- 자녀·가족 규칙 ----
def test_child_deduction_3_and_4():
    assert w.child_deduction(3) == 45_830 + 33_330 == 79_160
    assert w.child_deduction(4) == 112_490


def test_family_12_uses_note_formula():
    # 별표 2 비고: 12명 이상은 11명 세액 − (10명 세액 − 11명 세액) × 초과 인원, 최소 0
    fam10, fam11 = w.table_tax(5_000_000, 10)[0], w.table_tax(5_000_000, 11)[0]
    assert w.table_tax(5_000_000, 12)[0] == max(fam11 - (fam10 - fam11), 0)
    assert w.table_tax(5_000_000, 13)[0] == max(fam11 - (fam10 - fam11) * 2, 0)


# ---- 경계 ----
def test_below_table_is_zero():
    assert w.table_tax(769_999, 1)[0] == 0


def test_bracket_boundary_uses_different_rows():
    assert w.table_tax(2_999_999, 1)[0] != w.table_tax(3_000_000, 1)[0]


def test_under_1000_won_is_zero():
    # 표 세액이 1,000원 미만이면 0원
    small = [wage for wage in range(1_060_000, 1_200_000, 5_000) if 0 < w.table_tax(wage, 1)[0] < 1_000]
    for wage in small:
        assert tax(wage)[0] == 0


# ---- 계산 관계 ----
@pytest.mark.parametrize("wage", [1_505_000, 3_010_000, 6_010_000, 12_000_000])
def test_net_pay_identity_and_insurance_reuse(wage):
    r = w.net_pay(wage)
    ins = dataclasses.asdict(social_insurance(r.taxable_wage))["employee"]
    got = r.insurance_employee if isinstance(r.insurance_employee, dict) else dataclasses.asdict(r.insurance_employee)
    assert got == ins
    assert r.net_pay == wage - ins["total"] - r.income_tax - r.local_income_tax


def test_example_output():
    r = w.net_pay(3_010_000)
    assert r.net_pay == 2_635_750
    assert r.basis_label == "2026년 기준"
    assert r.table_effective_from == "2026-03-01"
    assert any("본인 1명 기준" in n for n in r.notes)


def test_nontaxable_is_excluded_from_taxable_wage():
    r = w.net_pay(3_210_000, nontaxable=200_000)
    assert r.taxable_wage == 3_010_000
    assert r.income_tax == 74_350


# ---- 잘못된 입력 → error (500 아님) ----
@pytest.mark.parametrize(
    "args",
    [
        {"monthly_wage": 3_000_000, "dependents": 0},
        {"monthly_wage": 3_000_000, "dependents": 2, "children": 2},
        {"monthly_wage": 3_000_000, "withholding_ratio": 90},
        {"monthly_wage": 1_000_000, "nontaxable": 2_000_000},
        {"monthly_wage": -1},
        {"monthly_wage": "삼백만원"},
    ],
)
def test_bad_inputs_return_error(args):
    assert "error" in run_tool("net_pay", args)


def test_missing_csv_returns_error(monkeypatch):
    def missing(*_a, **_k):
        raise w.WageTableError(w.TABLE_MISSING)

    monkeypatch.setattr(w, "load_wage_table", missing)
    r = run_tool("net_pay", {"monthly_wage": 3_000_000})
    assert "error" in r and "간이세액표" in r["error"]
    # 다른 도구는 그대로 동작한다
    assert "error" not in run_tool("check_minimum_wage", {"monthly_wage": 2_156_880, "weekly_hours": 40})


def test_child_age_range_drives_schema_text(monkeypatch):
    lo, hi = w.CHILD_AGE_RANGE
    desc = w.TOOL_SCHEMA["function"]["parameters"]["properties"]["children"]["description"]
    assert f"{lo}세 이상 {hi}세 이하" in desc


def test_other_rates_file_is_independent():
    other = dataclasses.replace(CURRENT, wage_table_file="없는파일.csv")
    with pytest.raises(w.WageTableError):
        w.table_tax(3_000_000, 1, rates=other)
