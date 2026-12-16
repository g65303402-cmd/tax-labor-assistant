"""급여대장·계약서함 순수 함수(ui/erp_helpers.py) 테스트. Streamlit 없이 돈다."""
import csv
import io
from datetime import date

from app.payroll_service import FIRST_MONTH, LAST_MONTH
from app.payroll_service import STALE_MESSAGE as SERVER_STALE
from app.tools.contract import REQUIRED
from ui.erp_helpers import (
    BUSINESS_MISSING_FIELDS,
    PAYROLL_CSV_COLUMNS,
    PAYROLL_MONTHS,
    STALE_MESSAGE,
    candidate_label,
    confirm_month_ok,
    contract_candidates,
    contract_rows,
    created_label,
    csv_safe,
    default_payroll_month,
    finalize_conflict_kind,
    infer_skipped,
    is_payroll_month,
    missing_needs_business,
    month_label,
    payroll_csv,
    payroll_detail_lines,
    payroll_filename,
    payroll_table_rows,
    payroll_totals,
    skipped_rows,
)

TODAY = date(2026, 12, 16)


def row(**overrides) -> dict:
    """GET /payroll/{ym}의 rows 한 줄 모양."""
    base = {
        "employee_id": 1, "employee_name": "김하늘", "employment_type": "employee", "gross_pay": 2_800_000,
        "nontaxable": 200_000, "insurance_employee": 245_000, "income_tax": 30_000, "local_income_tax": 3_000,
        "total_deduction": 278_000, "net_pay": 2_522_000, "employer_insurance": 280_000,
        "insurance_detail": {"pension": 117_000, "health": 92_000, "long_term_care": 12_000, "employment": 24_000,
                             "industrial_accident": 0},
        "notes": [], "status": "draft", "tax_year": 2026, "table_effective_from": "2026-03-01", "finalized_at": None,
    }
    base.update(overrides)
    return base


def payroll(rows: list[dict], status: str = "draft") -> dict:
    totals = None
    if rows:
        keys = ("gross_pay", "insurance_employee", "income_tax", "local_income_tax", "net_pay", "employer_insurance")
        totals = {k: sum(r[k] for r in rows) for k in keys}
        totals["labor_cost"] = totals["gross_pay"] + totals["employer_insurance"]
    return {"year_month": "2026-11", "status": status, "rows": rows, "totals": totals}


def test_month_range_matches_server():
    assert PAYROLL_MONTHS[0] == FIRST_MONTH and PAYROLL_MONTHS[-1] == LAST_MONTH and len(PAYROLL_MONTHS) == 10
    assert is_payroll_month("2026-03") and is_payroll_month("2026-12")
    for bad in ("2026-02", "2027-01", "2026-3", " 2026-03", None, 202603):
        assert not is_payroll_month(bad)
    assert default_payroll_month(TODAY) == "2026-12"
    assert default_payroll_month(date(2026, 1, 5)) == "2026-03"
    assert default_payroll_month(date(2027, 2, 1)) == "2026-12"
    assert default_payroll_month(date(2026, 7, 31)) == "2026-07"
    assert month_label("2026-03") == "2026년 3월" and month_label("x") == "x"


def test_confirm_month_must_match_exactly():
    assert confirm_month_ok("2026-11", "2026-11")
    for typed in ("", "2026-1", " 2026-11", "2026-11 ", "2026/11", "2026-12", None):
        assert not confirm_month_ok(typed, "2026-11"), typed
    assert not confirm_month_ok("2027-01", "2027-01")  # 범위 밖 달은 확정 대상이 아니다


def test_conflict_kinds_match_server_messages():
    assert STALE_MESSAGE == SERVER_STALE
    assert finalize_conflict_kind(SERVER_STALE) == "stale"
    assert finalize_conflict_kind("2026-11은 이미 확정되었습니다.") == "finalized"
    assert finalize_conflict_kind("알 수 없는 충돌") == "other"


def test_totals_use_server_values_and_labor_cost():
    rows = [row(), row(employee_id=2, employee_name="박프리", employment_type="freelancer", gross_pay=1_000_000,
                    nontaxable=0, insurance_employee=0, income_tax=30_000, local_income_tax=3_000,
                    total_deduction=33_000, net_pay=967_000, employer_insurance=0, insurance_detail={})]
    p = payroll(rows)
    t = payroll_totals(p)
    assert t["net_pay"] == 2_522_000 + 967_000
    assert t["deduction"] == 278_000 + 33_000
    assert t["labor_cost"] == p["totals"]["labor_cost"] == 3_800_000 + 280_000
    assert t["count"] == 2
    assert payroll_totals(payroll([])) is None and payroll_totals(None) is None


def test_table_rows_and_details():
    rows = [row(), row(employee_id=2, employee_name=None, employment_type="freelancer", insurance_detail={})]
    table = payroll_table_rows(rows)
    assert list(table[0])[:4] == ["이름", "지급액", "공제 합계", "실수령액"]
    assert table[0]["실수령액"] == "2,522,000원" and table[0]["사업주 4대보험"] == "280,000원"
    assert table[1]["이름"] == "(삭제된 직원 #2)" and table[1]["4대보험"] == "해당 없음"
    lines = payroll_detail_lines(rows[0])
    assert lines[0] == "비과세 200,000원 포함"
    assert "국민연금 117,000원" in lines[1] and "장기요양 12,000원" in lines[1]
    assert payroll_detail_lines(rows[1])[0] == "4대보험 해당 없음, 원천징수 3.3%"


def test_skipped_names_and_inferred_reasons():
    employees = [
        {"id": 1, "name": "김하늘", "hire_date": "2026-03-02", "termination_date": None},
        {"id": 2, "name": "신입", "hire_date": "2026-12-01", "termination_date": None},
        {"id": 3, "name": "퇴사자", "hire_date": "2026-03-02", "termination_date": "2026-10-31"},
        {"id": 4, "name": "늦게등록", "hire_date": "2026-04-01", "termination_date": None},
    ]
    named = skipped_rows([{"employee_id": 2, "reason": "입사 전"}, {"employee_id": 99, "reason": "계산 오류"}], employees)
    assert named == [{"employee_id": 2, "name": "신입", "reason": "입사 전"},
                     {"employee_id": 99, "name": "(삭제된 직원)", "reason": "계산 오류"}]
    inferred = infer_skipped(employees, [row()], "2026-11")
    assert [(s["name"], s["reason"]) for s in inferred] == [
        ("신입", "입사 전"), ("퇴사자", "퇴사 후"), ("늦게등록", "계산에 들어가지 않음 (다시 계산하면 반영)"),
    ]
    # 월말 입사·월초 퇴사는 그 달 대상 (문자열 비교 경계)
    edge = [{"id": 5, "name": "월말", "hire_date": "2026-11-30", "termination_date": None},
            {"id": 6, "name": "월초", "hire_date": "2026-03-02", "termination_date": "2026-11-01"}]
    assert all("다시 계산" in s["reason"] for s in infer_skipped(edge, [], "2026-11"))


def test_csv_formula_guard():
    for value in ("=1+1", "+cmd", "-2", "@SUM(A1)", "\tx", "\rx"):
        assert csv_safe(value) == "'" + value
    assert csv_safe("김하늘") == "김하늘" and csv_safe(-5) == -5 and csv_safe("a=b") == "a=b"


def _read(data: bytes) -> list[list[str]]:
    assert data.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM (엑셀 한글 호환)
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def test_payroll_csv_bom_columns_injection_and_quotes():
    rows = [row(), row(employee_id=2, employee_name="=1+1"), row(employee_id=3, employee_name='김,"따옴표"'),
            row(employee_id=4, employee_name="@박", employment_type="freelancer", insurance_detail={})]
    out = _read(payroll_csv(payroll(rows)))
    assert tuple(out[0]) == PAYROLL_CSV_COLUMNS
    assert len(out) == 1 + len(rows)  # 행 수 = 표시된 직원 수
    first = dict(zip(out[0], out[1], strict=True))
    assert first["연월"] == "2026-11" and first["이름"] == "김하늘" and first["고용 형태"] == "직원"
    assert first["지급액"] == "2800000" and first["국민연금"] == "117000" and first["실수령액"] == "2522000"
    assert first["상태"] == "미확정" and first["기준연도"] == "2026" and first["간이세액표 적용일"] == "2026-03-01"
    assert out[2][1] == "'=1+1" and out[3][1] == '김,"따옴표"' and out[4][1] == "'@박"
    assert out[4][5] == "0"  # 프리랜서 국민연금 칸은 0


def test_payroll_csv_empty_and_filename():
    out = _read(payroll_csv(payroll([], status="none")))
    assert out == [list(PAYROLL_CSV_COLUMNS)]
    assert payroll_filename("2026-03", "finalized") == "급여대장_2026-03.csv"
    assert payroll_filename("2026-03", "draft") == "급여대장_2026-03_미확정.csv"


def test_contract_candidates_order_and_labels():
    employees = [
        {"id": 1, "name": "프리", "employment_type": "freelancer", "termination_date": None},
        {"id": 2, "name": "퇴사", "employment_type": "employee", "termination_date": "2026-10-31"},
        {"id": 3, "name": "알바", "employment_type": "part_time", "termination_date": None},
        {"id": 4, "name": "직원", "employment_type": "employee", "termination_date": None},
    ]
    assert [e["id"] for e in contract_candidates(employees, TODAY)] == [3, 4, 2, 1]
    assert candidate_label(employees[1], TODAY) == "퇴사 · 직원 · 퇴사"


def test_contract_rows_newest_first():
    contracts = [
        {"id": 1, "employee_id": 1, "employee_name": "김하늘", "created_at": "2026-12-01T09:05:00+09:00",
         "contract_type": "permanent"},
        {"id": 3, "employee_id": 2, "employee_name": None, "created_at": "bad", "contract_type": "fixed_term"},
    ]
    rows = contract_rows(contracts)
    assert [r["id"] for r in rows] == [3, 1]
    assert rows[0]["직원"] == "(삭제된 직원)" and rows[0]["계약 형태"] == "기간제" and rows[0]["작성 시각"] == "bad"
    assert rows[1]["작성 시각"] == "2026-12-01 09:05"
    assert created_label(None) == "-"


def test_missing_business_fields_match_contract_tool():
    assert set(BUSINESS_MISSING_FIELDS) == {REQUIRED["employer_name"], REQUIRED["employees"]}
    assert missing_needs_business([REQUIRED["employer_name"], "근무 장소"])
    assert not missing_needs_business(["근무 장소", "임금 지급일"]) and not missing_needs_business(None)
