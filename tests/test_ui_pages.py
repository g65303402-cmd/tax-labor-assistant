"""ERP 멀티페이지 화면 스모크 (streamlit AppTest). API 서버 없이 돈다.

- 서버에 연결하지 못해도 6개 페이지가 예외 없이 '연결하지 못했습니다' 안내를 보인다 (AI 상담은 기존 안내).
- 기본 페이지는 대시보드다.
"""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py")
ERP_PAGES = ["views/dashboard.py", "views/employees.py", "views/payroll.py", "views/contracts.py",
             "views/tax_calendar.py"]


@pytest.fixture(autouse=True)
def _no_api(monkeypatch):
    # 닫힌 포트를 가리켜 '서버 꺼짐' 상태를 만든다. 모듈 수준 API_URL을 직접 바꾼다
    from ui import session
    monkeypatch.setattr(session, "API_URL", "http://127.0.0.1:9")
    session._health.clear()
    session.http_client.clear()
    yield
    session._health.clear()
    session.http_client.clear()


def _texts(at: AppTest) -> str:
    return " ".join(e.value for e in at.error) + " ".join(m.value for m in at.markdown)


def test_default_page_is_dashboard_and_survives_api_down():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "대시보드"
    assert "연결하지 못했습니다" in _texts(at)


@pytest.mark.parametrize("page", ERP_PAGES)
def test_erp_pages_show_connect_error(page):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page(page).run()
    assert not at.exception
    assert "연결하지 못했습니다" in _texts(at)
    assert any(b.label == "다시 시도" for b in at.button)


def test_chat_page_keeps_existing_screen():
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("views/chat.py").run()
    assert not at.exception
    assert at.title[0].value == "AI 상담"
    labels = {b.label for b in at.button}
    assert {"새 대화 시작", "주휴수당 계산", "근로계약서 만들기"} <= labels


# ---------- 가짜 API로 급여대장·계약서함 그리기 ----------
EMPLOYEES = [
    {"id": 1, "name": "김하늘", "employment_type": "employee", "hire_date": "2026-03-02", "termination_date": None,
     "wage_type": "monthly", "wage_amount": 2_800_000},
    {"id": 2, "name": "박프리", "employment_type": "freelancer", "hire_date": "2026-03-02", "termination_date": None,
     "wage_type": "monthly", "wage_amount": 1_000_000},
]
ROW = {
    "employee_id": 1, "employee_name": "김하늘", "employment_type": "employee", "gross_pay": 2_800_000,
    "nontaxable": 200_000, "insurance_employee": 245_000, "income_tax": 30_000, "local_income_tax": 3_000,
    "total_deduction": 278_000, "net_pay": 2_522_000, "employer_insurance": 280_000,
    "insurance_detail": {"pension": 117_000, "health": 92_000, "long_term_care": 12_000, "employment": 24_000},
    "notes": ["입사월입니다. 일할 계산을 하지 않고 월 전액으로 계산했습니다."], "status": "draft", "tax_year": 2026,
    "table_effective_from": "2026-03-01", "finalized_at": None,
}


def _payroll(status: str) -> dict:
    if status == "none":
        return {"year_month": "2026-12", "status": "none", "rows": [], "totals": None, "basis_label": None,
                "table_effective_from": None, "tax_year": None}
    row = {**ROW, "status": status}
    totals = {"gross_pay": 2_800_000, "insurance_employee": 245_000, "income_tax": 30_000, "local_income_tax": 3_000,
              "net_pay": 2_522_000, "employer_insurance": 280_000, "labor_cost": 3_080_000}
    return {"year_month": "2026-12", "status": status, "rows": [row], "totals": totals, "basis_label": "2026년 기준",
            "table_effective_from": "2026-03-01", "tax_year": 2026}


def _calendar() -> dict:
    """오늘(KST) 기준 가짜 세무 일정 응답: 이번 달 2건(하나는 이월) + 다음 달 1건 + 지난 기한 1건."""
    from datetime import timedelta

    from app.tools.tax_calendar import HOLIDAY_GAP_NOTE
    from ui.erp_helpers import kst_today

    today = kst_today()

    def ev(days: int, title: str, shifted: bool = False) -> dict:
        day = (today + timedelta(days=days)).isoformat()
        original = (today + timedelta(days=days - 1)).isoformat() if shifted else day
        return {"date": day, "original_date": original, "title": title, "who": "사업자", "legal_basis": "소득세법 제128조",
                "shifted": shifted}

    return {"basis_label": "2026년 기준", "from_date": today.isoformat(), "to_date": "2027-03-16",
            "events": [ev(-1, "지난 기한"), ev(0, "오늘 마감 원천세"), ev(3, "이월된 부가세", shifted=True),
                       ev(40, "다음 달 지급명세서")],
            "notes": ["임시공휴일은 반영하지 않았으니 홈택스에서 한 번 더 확인하세요.", HOLIDAY_GAP_NOTE]}


@pytest.fixture
def fake_api(monkeypatch):
    """ui.session.api를 가짜 라우터로 바꾼다. state로 응답을 고르고 calls에 호출을 남긴다."""
    from ui import session
    from ui.api_client import ApiResult

    state = {"employees": EMPLOYEES, "payroll": "draft", "contract": {"saved": False,
             "missing_fields": ["임금 지급일", "업무 내용"], "warnings": []},
             "business": {"configured": False}, "contracts": [], "other_months": "none", "fail": set(),
             "calendar": _calendar(), "bodies": []}
    calls: list[tuple[str, str]] = []

    def api(method, path, *, json=None, params=None, long=False):
        calls.append((method, path))
        if path in state["fail"]:
            return ApiResult(False, 500, error="서버 오류가 났습니다 (HTTP 500). 다시 시도해 주세요.", kind="http")
        if path == "/tools/tax_calendar":
            state["bodies"].append(json)
            return ApiResult(True, 200, data=state["calendar"])
        if path == "/employees":
            return ApiResult(True, 200, data={"employees": state["employees"], "count": len(state["employees"])})
        if path == "/business":
            return ApiResult(True, 200, data=state["business"])
        if path.startswith("/payroll/") and method == "GET":
            ym = path.split("/")[2]
            data = _payroll(state["payroll"] if ym == "2026-12" else state["other_months"])
            return ApiResult(True, 200, data={**data, "year_month": ym})
        if path.endswith("/finalize"):
            return state.get("finalize") or ApiResult(True, 200, data={"status": "finalized"})
        if path.endswith("/calculate"):
            return ApiResult(True, 200, data={**_payroll("draft"), "skipped": [{"employee_id": 2, "reason": "입사 전"}]})
        if path.endswith("/contracts") and method == "POST":
            return ApiResult(True, 200, data=state["contract"])
        if path == "/contracts":
            return ApiResult(True, 200, data={"contracts": state["contracts"], "count": len(state["contracts"])})
        return ApiResult(False, 404, error="이미 삭제되었거나 없는 항목입니다.", kind="http")

    monkeypatch.setattr(session, "is_demo", lambda: False)
    monkeypatch.setattr(session, "api", api)
    return state, calls


def _page(page: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page(page).run()
    assert not at.exception
    return at


def _all_text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption] + [w.value for w in at.warning]
    parts += [i.value for i in at.info] + [e.value for e in at.error]
    return " ".join(parts)


def test_payroll_draft_shows_totals_table_and_actions(fake_api):
    at = _page("views/payroll.py")
    assert at.title[0].value == "급여대장"
    labels = {b.label for b in at.button}
    assert {"다시 계산", "확정하기"} <= labels
    assert at.dataframe, "급여 표가 있어야 한다"
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["인건비 합계"] == "3,080,000원" and metrics["실수령 합계"] == "2,522,000원"
    text = _all_text(at)
    assert "일할 계산" in text and "간이세액표 적용일 2026-03-01" in text
    assert "박프리" in text  # 계산에 없는 직원은 '이번 달 계산하지 않은 직원'에 나온다


def test_payroll_finalized_has_no_recalculate(fake_api):
    fake_api[0]["payroll"] = "finalized"
    at = _page("views/payroll.py")
    labels = {b.label for b in at.button}
    assert "다시 계산" not in labels and "확정하기" not in labels and "급여 계산" not in labels
    assert "확정된 달은 다시 계산하지 않습니다" in _all_text(at)


def test_payroll_without_employees_shows_empty_state(fake_api):
    fake_api[0].update(employees=[], payroll="none")
    at = _page("views/payroll.py")
    assert "먼저 직원을 등록하세요" in _all_text(at)
    assert "급여 계산" not in {b.label for b in at.button}


def test_payroll_none_calculate_button_enabled(fake_api):
    fake_api[0]["payroll"] = "none"
    at = _page("views/payroll.py")
    calc = next(b for b in at.button if b.label == "급여 계산")
    assert not calc.disabled


def test_contracts_freelancer_disabled_and_missing_fields(fake_api):
    at = _page("views/contracts.py")
    assert at.title[0].value == "계약서함"
    create = next(b for b in at.button if b.label == "계약서 만들기")
    assert not create.disabled
    create.click().run()
    assert not at.exception
    text = _all_text(at)
    assert "저장되지 않았습니다" in text and "임금 지급일" in text
    assert any(b.label == "직원 정보 수정하러 가기" for b in at.button)
    assert ("POST", "/employees/1/contracts") in fake_api[1]
    at.selectbox(key="ct_emp").set_value(2).run()
    assert not at.exception
    assert next(b for b in at.button if b.label == "계약서 만들기").disabled
    assert "프리랜서는 근로계약서 대상이 아닙니다" in _all_text(at)


def test_payroll_finalize_dialog_requires_typed_month(fake_api):
    """확정 대화상자: 달을 비우거나 다르게 넣으면 [확정] 비활성, 정확히 넣으면 활성. 확정 요청은 보내지 않는다."""
    at = _page("views/payroll.py")
    next(b for b in at.button if b.label == "확정하기").click().run()
    assert not at.exception

    def confirm():
        return next(b for b in at.button if b.label == "확정")

    assert confirm().disabled
    box = at.text_input(key="pay_fin_typed_2026-12")
    box.input("2026-11").run()
    assert confirm().disabled and "다릅니다" in _all_text(at)
    at.text_input(key="pay_fin_typed_2026-12").input("2026-12 ").run()
    assert confirm().disabled
    at.text_input(key="pay_fin_typed_2026-12").input("2026-12").run()
    assert not confirm().disabled
    assert not any(path.endswith("/finalize") for _, path in fake_api[1])


def test_payroll_finalize_stale_conflict_keeps_draft(fake_api):
    """계산 뒤 직원 정보가 바뀌면 409 문구와 [다시 계산]이 나오고, 확정 요청은 한 번만 간다."""
    from ui.api_client import ApiResult

    state, calls = fake_api
    state["finalize"] = ApiResult(False, 409, error="계산 뒤에 직원 정보가 바뀌었습니다. 다시 계산하세요.", kind="http")
    at = _page("views/payroll.py")
    next(b for b in at.button if b.label == "확정하기").click().run()
    at.text_input(key="pay_fin_typed_2026-12").input("2026-12").run()
    next(b for b in at.button if b.label == "확정").click().run()
    assert not at.exception
    assert "계산 뒤에 직원 정보가 바뀌었습니다" in _all_text(at)
    assert sum(1 for _, path in calls if path.endswith("/finalize")) == 1
    recalc = next(b for b in at.button if b.label == "다시 계산" and b.key == "fin-recalc")
    recalc.click().run()
    assert not at.exception
    assert ("POST", "/payroll/2026-12/calculate") in calls
    assert not any(b.label == "확정" for b in at.button)  # 대화상자가 닫혔다


def test_payroll_finalize_success_closes_dialog(fake_api):
    _state, calls = fake_api
    at = _page("views/payroll.py")
    next(b for b in at.button if b.label == "확정하기").click().run()
    at.text_input(key="pay_fin_typed_2026-12").input("2026-12").run()
    next(b for b in at.button if b.label == "확정").click().run()
    assert not at.exception
    assert ("POST", "/payroll/2026-12/finalize") in calls
    assert not any(b.label == "확정" for b in at.button)


# ---------- 대시보드 (3-3) ----------
def test_dashboard_with_data_shows_cards_deadlines_and_missing_contract(fake_api):
    state, _calls = fake_api
    state["other_months"] = "finalized"
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["재직 직원"] == "2명"
    assert metrics["이번 달 인건비"] == "3,080,000원"  # 서버 totals.labor_cost 그대로
    assert metrics["계약서 미작성"] == "1명"  # 김하늘만 (프리랜서 박프리 제외)
    assert metrics["미확정 급여"] == "1개월"
    text = _all_text(at)
    assert "오늘 마감 원천세" in text and "이월된 부가세" in text and "지난 기한" not in text
    assert "다음 달 지급명세서" in text  # 다가오는 3건
    assert "오늘" in text and "D-3" in text
    assert any(b.label == "계약서 만들기" for b in at.button)
    body = state["bodies"][0]["arguments"]
    assert body == {"months_ahead": 2, "has_employees": True, "has_freelancers": True}  # 과세 유형 모름 → 생략


def test_dashboard_payroll_not_calculated_shows_link(fake_api):
    fake_api[0]["payroll"] = "none"
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert {m.label: m.value for m in at.metric}["이번 달 인건비"] == "계산 전"
    assert any(p.label == "급여 계산하기" for p in at.get("page_link"))


def test_dashboard_cards_fail_independently(fake_api):
    state, _ = fake_api
    state["fail"] = {"/contracts", "/tools/tax_calendar"}
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["재직 직원"] == "2명" and metrics["이번 달 인건비"] == "3,080,000원"
    assert "계약서 미작성" not in metrics
    assert "서버 오류" in _all_text(at)
    assert any(b.label == "다시 시도" for b in at.button)


# ---------- 세무 일정 (3-3) ----------
def test_tax_calendar_groups_by_month_with_notes(fake_api):
    state, _ = fake_api
    state["business"] = {"configured": True, "tax_type": "simplified"}
    at = _page("views/tax_calendar.py")
    text = _all_text(at)
    assert "오늘 마감 원천세" in text and "지난 기한" not in text
    assert "원래 기한" in text and "이월" in text  # 이월 표시
    assert "공휴일 목록" in text and "임시공휴일" in text  # 도구 안내 그대로
    headings = [m.value for m in at.markdown if m.value.startswith("#### ")]
    assert len(headings) >= 2  # 달별 묶음
    body = state["bodies"][-1]["arguments"]
    assert body["taxpayer_type"] == "simplified" and body["months_ahead"] == 3
    assert body["has_employees"] is True and body["has_freelancers"] is True


def test_tax_calendar_overrides_change_arguments(fake_api):
    state, _ = fake_api
    at = _page("views/tax_calendar.py")
    at.selectbox(key="tc_tax_type").set_value("general").run()
    at.toggle(key="tc_has_freelancers").set_value(False).run()
    at.segmented_control(key="tc_months").set_value(12).run()
    assert not at.exception
    body = state["bodies"][-1]["arguments"]
    assert body["taxpayer_type"] == "general" and body["has_freelancers"] is False and body["months_ahead"] == 12


def test_tax_calendar_empty_and_error(fake_api):
    state, _ = fake_api
    state["calendar"] = {**_calendar(), "events": []}
    at = _page("views/tax_calendar.py")
    assert "이 기간에 해당하는 기한이 없습니다" in _all_text(at)
    state["calendar"] = {"error": "도구 인자 오류: x"}
    at = _page("views/tax_calendar.py")
    assert "세무 기한을 불러오지 못했습니다" in _all_text(at)


# ---------- AI 상담: 등록 직원 정보 토글·배지 (3-3) ----------
class _FakeResponse:
    status_code = 200

    def __init__(self, data: dict):
        self._data = data
        self.headers = {"content-type": "application/json"}

    def json(self) -> dict:
        return self._data


@pytest.fixture
def fake_chat(monkeypatch):
    """/health의 employee_context와 /chat 응답을 가짜로. 보낸 본문은 sent에 남는다."""
    import httpx

    from ui import session

    state = {"health": {"status": "ok", "demo_mode": False, "employee_context": True}, "sent": [],
             "used": {"employee_id": 1, "fields": ["monthly_wage", "dependents", "children"], "note": None}}
    monkeypatch.setattr(session, "health", lambda: state["health"])

    def post(url, json=None, **_kw):
        state["sent"].append(json)
        return _FakeResponse({"answer": "김하늘 님의 실수령액은 약 250만원입니다.", "tool_calls": [], "documents": [],
                              "contract_draft": {}, "employee_context_used": state["used"]})

    monkeypatch.setattr(httpx, "post", post)
    return state


def _chat() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("views/chat.py").run()
    assert not at.exception
    return at


def test_chat_toggle_visible_and_sends_flag_with_badge(fake_chat):
    at = _chat()
    toggle = at.toggle(key="use_employee_data")
    assert toggle.label == "등록 직원 정보 사용" and toggle.value is True  # 기본 켬
    at.chat_input[0].set_value("김하늘 이번 달 실수령액 얼마야?").run()
    assert not at.exception
    assert fake_chat["sent"][-1]["use_employee_data"] is True
    text = " ".join(m.value for m in at.markdown)
    assert "등록 정보 사용: 월급·가족 수·자녀 수" in text
    at.run()  # 다시 그려도 배지가 남는다 (메시지에 저장)
    assert "등록 정보 사용: 월급·가족 수·자녀 수" in " ".join(m.value for m in at.markdown)


def test_chat_toggle_off_sends_false(fake_chat):
    fake_chat["used"] = None
    at = _chat()
    at.toggle(key="use_employee_data").set_value(False).run()
    at.chat_input[0].set_value("주휴수당 얼마야?").run()
    assert fake_chat["sent"][-1]["use_employee_data"] is False
    assert "등록 정보 사용" not in " ".join(m.value for m in at.markdown)


def test_chat_toggle_hidden_when_server_disallows(fake_chat):
    fake_chat["health"] = {"status": "ok", "demo_mode": True, "employee_context": False}
    at = _chat()
    assert not at.toggle
    at.chat_input[0].set_value("김하늘 실수령액?").run()
    assert "use_employee_data" not in fake_chat["sent"][-1]  # 데모·클라우드에서는 보내지 않는다


def test_chat_context_note_shown(fake_chat):
    fake_chat["used"] = {"employee_id": None, "fields": [], "note": "같은 이름이 여러 명이라 등록 정보를 쓰지 않았습니다."}
    at = _chat()
    at.chat_input[0].set_value("김하늘 월급?").run()
    assert not at.exception
    assert "같은 이름이 여러 명" in " ".join(c.value for c in at.caption)
    assert "등록 정보 사용" not in " ".join(m.value for m in at.markdown)


def test_dashboard_demo_tour_shows_and_closes(fake_api, monkeypatch):
    from ui import session

    monkeypatch.setattr(session, "is_demo", lambda: True)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    text = _all_text(at)
    assert "처음 오셨나요" in text and "지난달까지의 급여" in text  # 날짜에 묶인 월 숫자는 쓰지 않는다
    labels = [p.label for p in at.get("page_link")]
    assert {"1. 급여대장", "2. 계약서함", "3. 직원 관리", "4. AI 상담"} <= set(labels)
    at.button(key="tour-close").click().run()
    assert "처음 오셨나요" not in _all_text(at)
    at.switch_page("views/payroll.py").run()
    at.switch_page("views/dashboard.py").run()
    assert "처음 오셨나요" not in _all_text(at)  # 다른 페이지에 갔다 와도 닫힌 채로


def test_dashboard_tour_hidden_outside_demo(fake_api):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "처음 오셨나요" not in _all_text(at)
    assert not any(p.label == "1. 급여대장" for p in at.get("page_link"))


# ---------- 사업자번호로 과세 유형 채우기 ----------
@pytest.fixture
def business_tab(fake_api, monkeypatch):
    """직원 관리 > 사업장 정보 탭을 연다. /business/lookup 응답은 lookup["response"]로 고른다."""
    from ui import session
    from ui.api_client import ApiResult

    state, calls = fake_api
    state["business"] = {"configured": True, "name": "다온분식", "address": "", "employee_count": 3,
                         "tax_type": "simplified", "industry": None, "company_size": "under_150"}
    lookup = {"response": ApiResult(True, 200, data={
        "result": "found", "tax_type": "general", "tax_type_raw": "일반과세자", "business_state": "active",
        "closed_date": None, "messages": ["국세청 조회 결과 '일반과세자'로 확인되어 과세 유형을 입력했습니다."]}),
        "bodies": []}
    inner = session.api

    def api(method, path, *, json=None, params=None, long=False):
        if path == "/business/lookup":
            calls.append((method, path))
            lookup["bodies"].append(json)
            return lookup["response"]
        if path == "/business" and method == "PUT":
            state["bodies"].append(json)
            return ApiResult(True, 200, data={"configured": True, **json})
        return inner(method, path, json=json, params=params, long=long)

    monkeypatch.setattr(session, "api", api)
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.session_state["employees_tab"] = "사업장 정보"
    at.switch_page("views/employees.py").run()
    assert not at.exception
    return at, lookup, state, calls


def test_lookup_fills_tax_type_without_saving_number(business_tab):
    at, lookup, state, calls = business_tab
    assert at.session_state["bf_tax_type"] == "simplified"
    at.text_input(key="bn_number").input("123-45-67890").run()
    at.button(key="bn-lookup").click().run()
    assert not at.exception
    assert lookup["bodies"] == [{"business_number": "1234567890"}]
    assert at.session_state["bf_tax_type"] == "general"
    text = _all_text(at) + " ".join(s.value for s in at.success)
    assert "일반과세자" in text and "'간이과세자'에서 '일반과세자'로 바꿨습니다" in text
    assert ("PUT", "/business") not in calls  # 조회만으로는 저장하지 않는다
    at.button(key="bf-submit").click().run()
    assert state["bodies"] and "1234567890" not in str(state["bodies"][-1])
    assert state["bodies"][-1]["tax_type"] == "general"


def test_lookup_bad_format_does_not_call_server(business_tab):
    at, lookup, _state, _calls = business_tab
    at.text_input(key="bn_number").input("12345").run()
    at.button(key="bn-lookup").click().run()
    assert not lookup["bodies"] and "숫자 10자리" in _all_text(at)
    assert at.session_state["bf_tax_type"] == "simplified"


def test_lookup_failure_keeps_form_and_shows_server_message(business_tab):
    from ui.api_client import ApiResult

    at, lookup, _state, _calls = business_tab
    lookup["response"] = ApiResult(False, 503, data={"error": "조회 기능이 설정되지 않았습니다. 과세 유형을 직접 선택해 주세요.",
                                                     "reason": "no_key"}, error="x", kind="http")
    at.text_input(key="bn_number").input("1234567890").run()
    at.button(key="bn-lookup").click().run()
    assert "조회 기능이 설정되지 않았습니다" in _all_text(at)
    assert at.session_state["bf_tax_type"] == "simplified"


def test_lookup_closed_warns_and_keeps_tax_type(business_tab):
    from ui.api_client import ApiResult

    at, lookup, _state, _calls = business_tab
    lookup["response"] = ApiResult(True, 200, data={
        "result": "found", "tax_type": None, "tax_type_raw": "일반과세자", "business_state": "closed",
        "closed_date": "2026-03-31", "messages": ["폐업(2026-03-31)으로 조회됩니다. 과세 유형은 입력하지 않았습니다."]})
    at.text_input(key="bn_number").input("1234567890").run()
    at.button(key="bn-lookup").click().run()
    assert any("폐업(2026-03-31)" in w.value for w in at.warning)
    assert at.session_state["bf_tax_type"] == "simplified"
