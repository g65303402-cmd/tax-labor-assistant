"""ERP 화면 순수 함수(ui/erp_helpers.py) 테스트. Streamlit 없이 돈다."""
from datetime import UTC, date, datetime, time

from app.store import BUSINESS_COLUMNS, EMPLOYEE_COLUMNS
from app.store.models import BusinessIn, EmployeeIn
from app.tools.rates import EMPLOYMENT_STABILITY_RATES
from app.tools.tax_rates import CURRENT as TAX_RATES
from tests.conftest import employee_body
from ui.erp_helpers import (
    BUSINESS_FIELD_LABELS,
    BUSINESS_FIELDS,
    COMPANY_SIZE_LABELS,
    EMPLOYEE_FIELDS,
    INDUSTRY_LABELS,
    business_to_form,
    count_active,
    employee_rows,
    employee_to_form,
    field_messages,
    finalized_months,
    form_to_business,
    form_to_employee,
    industry_label,
    kst_today,
    precheck_employee,
    retention_message,
    retire_body,
    status_label,
    wage_label,
)

TODAY = date(2026, 12, 16)


def stored(**overrides) -> dict:
    """GET /employees/{id} 모양의 직원 (id·작성 시각 포함)."""
    body = EmployeeIn(**employee_body(**overrides)).model_dump()
    return {"id": 7, "created_at": "2026-12-01T09:00:00+09:00", "updated_at": "2026-12-01T09:00:00+09:00", **body}


def test_field_lists_match_api():
    assert EMPLOYEE_FIELDS == EMPLOYEE_COLUMNS
    assert BUSINESS_FIELDS == BUSINESS_COLUMNS == tuple(BUSINESS_FIELD_LABELS)
    assert set(COMPANY_SIZE_LABELS) == set(EMPLOYMENT_STABILITY_RATES)
    assert set(INDUSTRY_LABELS) == set(TAX_RATES.value_added_ratios)
    assert industry_label("unknown_key") == "unknown_key" and industry_label(None) == "-"


def test_field_messages_labels_and_hidden_fields():
    fields = [
        {"field": "hire_date", "message": "YYYY-MM-DD 형식이어야 합니다."},
        {"field": "work_days.0", "message": "근무 요일은 월·화·수·목·금·토·일 중에서 고르세요."},
        {"field": "(알 수 없는 항목)", "message": "저장하지 않는 항목입니다."},
        {"field": "body", "message": "퇴사일이 입사일보다 이릅니다."},
        {"field": "secret_key", "message": "알 수 없음"},
        {"field": "body", "message": "퇴사일이 입사일보다 이릅니다."},  # 중복은 한 번만
        "깨진 항목",
    ]
    assert field_messages(fields) == [
        "입사일: YYYY-MM-DD 형식이어야 합니다.",
        "근무 요일: 근무 요일은 월·화·수·목·금·토·일 중에서 고르세요.",
        "저장하지 않는 항목입니다.",
        "퇴사일이 입사일보다 이릅니다.",
        "알 수 없음",  # 사전에 없는 필드 이름은 노출하지 않는다
    ]
    assert field_messages([{"field": "name", "message": ""}], BUSINESS_FIELD_LABELS) == ["사업장 이름: 입력값을 확인하세요."]
    assert field_messages(None) == []


def test_edit_round_trip_keeps_hidden_fields():
    """PUT 전체 교체: 폼에 안 보이는 필드(근무 장소·계약 종료일 등)도 그대로 왕복하고, API 검증을 통과한다."""
    original = stored(contract_type="fixed_term", end_date="2027-03-01", weekly_holiday="일", pay_day=25)
    form = employee_to_form(original, TODAY)
    assert form["start_time"] == time(9, 0) and form["hire_date"] == date(2026, 3, 2)
    assert form["weekly_hours_manual"] is False  # 요일·시각이 있으면 자동 계산
    body = form_to_employee(form, original)
    assert set(body) == set(EMPLOYEE_FIELDS)
    for key in ("workplace", "job_description", "pay_day", "contract_type", "end_date", "weekly_holiday", "pay_method",
                "dependents", "children", "nontaxable", "work_days", "start_time", "end_time"):
        assert body[key] == original[key], key
    assert body["weekly_hours"] is None  # 자동 → null (요일을 바꾸면 서버가 다시 계산)
    assert EmployeeIn(**body).weekly_hours == 40


def test_form_conversion_empty_values_and_times():
    form = employee_to_form(None, TODAY)
    form.update(name="  새직원 ", workplace="  ", job_description="", pay_day=None, end_date=date(2027, 1, 1),
                start_time=time(10, 30), end_time=time(15, 0), break_minutes=30, work_days=["금", "월"])
    body = form_to_employee(form)
    assert body["name"] == "새직원" and body["hire_date"] == "2026-12-16"
    assert body["workplace"] is None and body["job_description"] is None and body["pay_day"] is None
    assert body["end_date"] is None  # 무기 계약이면 종료일을 보내지 않는다
    assert body["start_time"] == "10:30" and body["end_time"] == "15:00" and body["work_days"] == ["월", "금"]
    EmployeeIn(**body)
    form.update(has_times=False)
    body = form_to_employee(form)
    assert body["start_time"] is None and body["end_time"] is None and body["break_minutes"] == 0


def test_manual_weekly_hours_for_hourly_without_schedule():
    original = stored(wage_type="hourly", wage_amount=11_000, nontaxable=0, work_days=[], start_time=None,
                      end_time=None, break_minutes=0, weekly_hours=15)
    form = employee_to_form(original, TODAY)
    assert form["weekly_hours_manual"] is True and form["weekly_hours"] == 15
    body = form_to_employee(form, original)
    assert body["weekly_hours"] == 15 and body["nontaxable"] == 0
    EmployeeIn(**body)


def test_freelancer_forces_monthly_and_keeps_hidden_fields():
    original = stored()
    form = employee_to_form(original, TODAY)
    form.update(employment_type="freelancer", wage_type="hourly", dependents=9)  # 숨겨진 칸의 값은 무시
    body = form_to_employee(form, original)
    assert body["wage_type"] == "monthly" and body["dependents"] == original["dependents"]
    assert precheck_employee(body) == []
    EmployeeIn(**body)
    assert precheck_employee({**body, "wage_type": "hourly"})  # 화면 전 확인에서도 막는다


def test_precheck_blank_name_and_date():
    assert precheck_employee({"name": "  ", "hire_date": None}) == ["이름: 이름을 입력하세요.", "입사일: 입사일을 고르세요."]


def test_retire_body_full_put_and_recalculated_hours():
    original = stored()
    body = retire_body(original, date(2026, 11, 30))
    assert set(body) == set(EMPLOYEE_FIELDS) and body["termination_date"] == "2026-11-30"
    assert body["weekly_hours"] is None and body["workplace"] == original["workplace"]
    EmployeeIn(**body)


def test_rows_labels_and_status():
    employees = [
        {**stored(termination_date="2026-10-31"), "id": 1, "name": "퇴사자"},
        {**stored(), "id": 2},
        {**stored(employment_type="freelancer", wage_amount=1_500_000, nontaxable=0), "id": 3},
        {**stored(wage_type="hourly", wage_amount=11_000, nontaxable=0), "id": 4, "termination_date": "2027-01-31"},
    ]
    rows = employee_rows(employees, TODAY)
    assert [r["id"] for r in rows] == [2, 3, 4, 1]  # 재직자 먼저
    assert rows[0]["임금"] == "월급 2,800,000원" and rows[1]["임금"] == "월 보수 1,500,000원"
    assert rows[2]["임금"] == "시급 11,000원" and rows[2]["상태"] == "퇴사 예정" and rows[3]["상태"] == "퇴사"
    assert rows[1]["유형"] == "프리랜서" and wage_label({}) == "-"
    assert count_active(employees, TODAY) == 3 and status_label({}, TODAY) == "재직"


def test_business_form_round_trip():
    assert business_to_form({"configured": False})["name"] == ""
    stored_biz = {"configured": True, "name": "다온분식", "address": "서울", "employee_count": 3,
                  "tax_type": "general", "industry": None, "company_size": "under_150"}
    form = business_to_form(stored_biz)
    form["industry"] = "retail_food"  # 일반과세자면 업종을 보내지 않는다
    body = form_to_business(form)
    assert body["industry"] is None and BusinessIn(**body).name == "다온분식"
    body = form_to_business({**form, "tax_type": "simplified"})
    assert body["industry"] == "retail_food"
    BusinessIn(**body)


def test_kst_today_around_midnight():
    assert kst_today(datetime(2026, 12, 16, 14, 59, tzinfo=UTC)) == date(2026, 12, 16)  # KST 23:59
    assert kst_today(datetime(2026, 12, 16, 15, 1, tzinfo=UTC)) == date(2026, 12, 17)  # KST 00:01


def test_retention_message_and_finalized_months():
    server = (
        "확정된 급여대장이나 저장된 근로계약서가 있습니다. 근로계약서·임금대장은 3년간 보존해야 합니다(근로기준법 제42조). "
        "퇴사 처리(퇴사일 입력)를 권합니다. 그래도 삭제하려면 ?force=true를 붙이세요. 삭제하면 계약서·급여 기록도 함께 지워집니다."
    )
    msg = retention_message(server)
    assert "force" not in msg and "3년간 보존" in msg and msg.endswith("함께 지워집니다.")
    payrolls = [
        {"year_month": "2026-03", "rows": [{"employee_id": 7, "status": "finalized"}]},
        {"year_month": "2026-04", "rows": [{"employee_id": 7, "status": "draft"}]},
        {"year_month": "2026-05", "rows": [{"employee_id": 8, "status": "finalized"}]},
        None,
    ]
    assert finalized_months(payrolls, 7) == ["2026-03"]
