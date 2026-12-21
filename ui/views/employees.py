"""직원 관리 페이지. 탭: [직원] [사업장 정보].

- 직원: 목록 표 → 행 선택 → 상세(수정·퇴사 처리·삭제). 등록·수정 폼은 GET으로 불러온 모든 필드를 PUT으로 왕복한다.
- 삭제는 2단 확인: 대화상자 1단계 → 409면 3년 보존 경고 + 체크박스 → ?force=true.
- 사업장 정보: GET/PUT /business (전체 교체).
직원 데이터는 HTTP API로만 다룬다 (app.store 불러오기 금지). 로그·토스트에 이름·금액을 넣지 않는다.
"""
from __future__ import annotations

import html
import re
from datetime import date

import streamlit as st

from ui.components import empty_state, error_box, page_header
from ui.erp_helpers import (
    BUSINESS_FIELD_LABELS,
    COMPANY_SIZE_LABELS,
    CONTRACT_TYPE_LABELS,
    DAYS,
    EMPLOYMENT_TYPE_LABELS,
    FIELD_LABELS,
    INDUSTRY_LABELS,
    PAYROLL_MONTHS,
    PII_HELP,
    RETENTION_WARNING,
    TAX_TYPE_LABELS,
    WAGE_TYPE_LABELS,
    business_to_form,
    employee_rows,
    employee_to_form,
    finalized_months,
    form_to_business,
    form_to_employee,
    industry_label,
    is_retired,
    kst_today,
    precheck_employee,
    retention_message,
    retire_body,
    status_label,
    wage_label,
    won,
    work_summary,
)
from ui.session import api, finish_action, is_busy, release_other_actions, start_action, take_action

SS = st.session_state
SAVE, RETIRE, DELETE, FORCE, BUSINESS = (
    "employees-save", "employees-retire", "employees-delete", "employees-force", "employees-business",
)
FORM_PREFIX = "ef_"
FORM_KEYS = (
    "name", "employment_type", "hire_date", "termination_date", "wage_type", "wage_amount", "weekly_hours_manual",
    "weekly_hours", "work_days", "has_times", "start_time", "end_time", "break_minutes", "workplace", "job_description",
    "pay_day", "contract_type", "end_date", "weekly_holiday", "pay_method", "social_insurance", "dependents", "children",
    "nontaxable",
)
DATE_MIN, DATE_MAX = date(1990, 1, 1), date(2030, 12, 31)


# ---------- 상태 전환 (버튼 콜백) ----------
def flash(message: str) -> None:
    """다음 실행에서 한 번 보여 줄 토스트."""
    SS["emp_flash"] = message


def start_add() -> None:
    SS["employees_mode"] = "add"
    SS.pop("emp_original", None)
    _init_form(None)


def start_edit(employee_id: int) -> None:
    SS["employees_mode"] = "edit"
    SS["emp_edit_id"] = employee_id
    SS.pop("emp_original", None)  # 폼을 열 때 GET으로 최신값을 다시 읽는다


def back_to_list() -> None:
    SS["employees_mode"] = None
    for k in FORM_KEYS:
        SS.pop(FORM_PREFIX + k, None)


def start_retire(employee_id: int) -> None:
    SS["emp_selected"] = employee_id
    SS["emp_retire"] = employee_id


def table_key() -> str:
    """삭제 뒤에는 표 선택을 비우려고 키를 바꾼다."""
    return f"emp_table_{SS.get('emp_table_ver', 0)}"


def reset_selection() -> None:
    SS["emp_selected"] = None
    SS["emp_table_ver"] = SS.get("emp_table_ver", 0) + 1


def on_table_select() -> None:
    """표에서 행을 고르면 그 직원의 상세를 연다."""
    rows = SS.get(table_key(), {}).get("selection", {}).get("rows", [])
    ids = SS.get("emp_row_ids", [])
    SS["emp_selected"] = ids[rows[0]] if rows and rows[0] < len(ids) else None
    SS.pop("emp_retire", None)


def _init_form(employee: dict | None) -> None:
    for k, v in employee_to_form(employee, kst_today()).items():
        SS[FORM_PREFIX + k] = v


def _form_values() -> dict:
    return {k: SS.get(FORM_PREFIX + k) for k in FORM_KEYS}


# ---------- 삭제 대화상자 ----------
def _count_records(employee_id: int) -> tuple[int | None, list[str]]:
    """이 직원의 저장된 계약서 수와 확정 급여가 있는 달 (조회 실패한 쪽은 None·빈 목록)."""
    contracts = api("GET", "/contracts", params={"employee_id": employee_id})
    n_contracts = contracts.data.get("count") if contracts.ok else None
    payrolls = []
    for ym in PAYROLL_MONTHS:
        r = api("GET", f"/payroll/{ym}")
        if r.ok:
            payrolls.append(r.data)
    return n_contracts, finalized_months(payrolls, employee_id)


@st.dialog("직원 삭제", width="small")
def delete_dialog() -> None:
    state = SS.get("emp_delete")
    if not state:
        return
    eid, name = state["id"], state["name"]

    def to_retire() -> None:
        SS.pop("emp_delete", None)
        start_retire(eid)

    if state["stage"] == 1:
        st.markdown(f"**{name}** 직원을 삭제할까요? 삭제는 되돌릴 수 없습니다.")
        st.info("퇴사 처리가 더 안전합니다. 퇴사일을 넣으면 기록은 그대로 남고, 그 뒤 달의 급여 계산에서 빠집니다.",
                icon=":material/lightbulb:")
        if state.get("error"):
            error_box(state.pop("error"), "dlg-delete")
        with st.container(horizontal=True, gap="small", key="dlg-actions-1"):
            if st.button("퇴사 처리로 바꾸기", icon=":material/logout:", key="dlg-retire-1", on_click=to_retire,
                         disabled=is_busy()):
                st.rerun()
            st.button("삭제 확인", icon=":material/delete:", key="dlg-delete-1", disabled=is_busy(),
                      on_click=start_action, args=(DELETE, {"id": eid}))
        if (payload := take_action(DELETE)) is not None:
            done = False
            try:
                if payload.get("id") == eid:
                    with st.spinner("삭제하는 중…"):
                        res = api("DELETE", f"/employees/{eid}")
                    if res.ok or res.status == 404:
                        done = True
                        SS.pop("emp_delete", None)
                        reset_selection()
                        flash("직원을 삭제했습니다." if res.ok else "이미 삭제된 직원입니다. 목록을 새로 불러왔습니다.")
                    elif res.status == 409:
                        with st.spinner("보존 대상 기록을 확인하는 중…"):
                            n_contracts, months = _count_records(eid)
                        SS["emp_delete"] = {**state, "stage": 2, "message": retention_message(res.error),
                                            "contracts": n_contracts, "months": months}
                    else:
                        state["error"] = res
            finally:
                finish_action()
            st.rerun(scope="app" if done else "fragment")
        return

    # 2단계: 보존 의무 경고 + 체크박스 → ?force=true
    st.markdown(f"**{name}** 직원에게 보존해야 하는 기록이 있습니다.")
    # 서버 문구 + 3년 보존 경고를 빨간 주의 상자 하나로 (경고색은 '주의' 의미에만 쓴다)
    st.error(f"{state.get('message') or ''}\n\n**{RETENTION_WARNING}**".strip(), icon=":material/gavel:")
    counts = []
    if state.get("contracts"):
        counts.append(f"저장된 근로계약서 {state['contracts']}건")
    if state.get("months"):
        counts.append(f"확정된 급여대장 {len(state['months'])}개월 ({', '.join(state['months'])})")
    if counts:
        st.markdown("**함께 지워지는 기록**\n\n" + "\n".join(f"- {c}" for c in counts))
    agreed = st.checkbox("보존 의무를 확인했고 기록까지 모두 삭제합니다", key=f"dlg-agree-{eid}")
    if state.get("error"):
        error_box(state.pop("error"), "dlg-force")
    st.button("기록까지 삭제", icon=":material/delete_forever:", key="dlg-force", disabled=not agreed or is_busy(),
              width="stretch", on_click=start_action, args=(FORCE, {"id": eid}))
    with st.container(horizontal=True, gap="small", key="dlg-actions-2"):
        if st.button("퇴사 처리로 바꾸기", icon=":material/logout:", key="dlg-retire-2", on_click=to_retire,
                     disabled=is_busy()):
            st.rerun()
        if st.button("취소", key="dlg-cancel", disabled=is_busy()):
            SS.pop("emp_delete", None)
            st.rerun()
    if (payload := take_action(FORCE)) is not None:
        done = False
        try:
            if payload.get("id") == eid and agreed:
                with st.spinner("삭제하는 중…"):
                    res = api("DELETE", f"/employees/{eid}", params={"force": "true"})
                if res.ok or res.status == 404:
                    done = True
                    SS.pop("emp_delete", None)
                    reset_selection()
                    flash("직원과 기록을 삭제했습니다." if res.ok else "이미 삭제된 직원입니다. 목록을 새로 불러왔습니다.")
                else:
                    state["error"] = res
        finally:
            finish_action()
        st.rerun(scope="app" if done else "fragment")


def open_delete(employee: dict) -> None:
    SS["emp_delete"] = {"id": employee["id"], "name": employee["name"], "stage": 1}
    SS.pop(f"dlg-agree-{employee['id']}", None)
    delete_dialog()


# ---------- 직원 목록·상세 ----------
def render_detail(employee: dict) -> None:
    today = kst_today()
    eid = employee["id"]
    with st.container(key="emp-detail"):
        with st.container(horizontal=True, gap="small", vertical_alignment="center", key="emp-detail-head"):
            st.markdown(f"<span class='emp-name'>{html.escape(employee['name'])}</span>", unsafe_allow_html=True)
            status = status_label(employee, today)
            st.badge(status, color="green" if status == "재직" else "gray")
        left, right = st.columns(2)
        with left:
            st.markdown(f"**고용 형태** · {EMPLOYMENT_TYPE_LABELS.get(employee['employment_type'], '-')}")
            st.markdown(f"**임금** · {wage_label(employee)}")
            st.markdown(f"**입사일** · {employee.get('hire_date') or '-'}"
                        + (f" · **퇴사일** {employee['termination_date']}" if employee.get("termination_date") else ""))
        with right:
            if employee["employment_type"] != "freelancer":
                st.markdown(f"**근무** · {work_summary(employee)}")
                st.markdown(f"**공제대상가족** · {employee.get('dependents', 1)}명 (자녀 {employee.get('children', 0)}명)")
            else:
                st.markdown("**4대보험** · 해당 없음 (사업소득 원천징수 3.3%)")

        with st.container(horizontal=True, gap="small", key="emp-detail-actions"):
            busy = is_busy()
            st.button("수정", icon=":material/edit:", key="emp-edit", on_click=start_edit, args=(eid,), disabled=busy)
            st.button("퇴사일 변경" if employee.get("termination_date") else "퇴사 처리", icon=":material/logout:",
                      key="emp-retire", on_click=start_retire, args=(eid,), disabled=busy)
            if st.button("삭제", icon=":material/delete:", key="emp-delete", disabled=busy):
                open_delete(employee)

        if SS.get("emp_retire") == eid:
            with st.container(border=True, key="emp-retire-box"):
                st.markdown("**퇴사 처리** · 퇴사일을 넣으면 기록은 남고, 그 뒤 달의 급여 계산에서 빠집니다.")
                default = date.fromisoformat(employee["termination_date"]) if employee.get("termination_date") else today
                end = st.date_input("퇴사일", value=default, min_value=DATE_MIN, max_value=DATE_MAX,
                                    key=f"retire-date-{eid}", format="YYYY-MM-DD")
                if err := SS.pop("retire_error", None):
                    error_box(err, "retire", FIELD_LABELS)
                c1, c2 = st.columns(2)
                c1.button("퇴사일 저장", icon=":material/check:", key="retire-save", width="stretch",
                          disabled=is_busy(), on_click=start_action, args=(RETIRE, {"id": eid}))
                if c2.button("취소", key="retire-cancel", width="stretch", disabled=is_busy()):
                    SS.pop("emp_retire", None)
                    st.rerun()
                if (payload := take_action(RETIRE)) is not None:
                    try:
                        if payload.get("id") == eid:
                            with st.spinner("저장하는 중…"):
                                res = api("PUT", f"/employees/{eid}", json=retire_body(employee, end))
                            if res.ok:
                                SS.pop("emp_retire", None)
                                flash("퇴사 처리했습니다.")
                            else:
                                SS["retire_error"] = res
                    finally:
                        finish_action()
                    st.rerun()


def render_list(demo: bool) -> None:
    res = api("GET", "/employees")
    if not res.ok:
        error_box(res, "employees")
        return
    employees: list[dict] = res.data.get("employees", [])
    today = kst_today()

    with st.container(horizontal=True, vertical_alignment="center", key="emp-toolbar"):
        active = sum(1 for e in employees if not is_retired(e, today))
        st.markdown(f"**직원 {len(employees)}명** <span class='muted'>· 재직 {active}명</span>", unsafe_allow_html=True)
        st.button("직원 추가", type="primary", icon=":material/person_add:", key="emp-add", on_click=start_add,
                  disabled=is_busy())

    if not employees:
        empty_state("employees", ":material/group_add:", "아직 등록된 직원이 없습니다. 첫 직원을 등록해 보세요.",
                    button="직원 추가", on_click=start_add, primary=False)
        return
    if demo and any(str(e.get("name", "")).startswith("샘플") for e in employees):
        st.caption(":material/info: 샘플 직원은 가상 인물입니다.")

    rows = employee_rows(employees, today)
    SS["emp_row_ids"] = [r["id"] for r in rows]
    st.dataframe(
        [{k: v for k, v in r.items() if k != "id"} for r in rows],
        hide_index=True, key=table_key(), on_select=on_table_select, selection_mode="single-row",
        # 모바일(390px)에서도 이름·임금·상태가 먼저 보이도록 순서와 폭을 정한다
        column_order=("이름", "임금", "상태", "유형", "입사일"),
        column_config={
            "이름": st.column_config.TextColumn(width="small"),
            "임금": st.column_config.TextColumn(width="medium"),
            "상태": st.column_config.TextColumn(width="small"),
            "유형": st.column_config.TextColumn(width="small"),
            "입사일": st.column_config.TextColumn(width="small"),
        },
    )
    selected = next((e for e in employees if e["id"] == SS.get("emp_selected")), None)
    if selected is None:
        st.caption(":material/touch_app: 표에서 직원을 고르면 상세 정보 · 수정 · 퇴사 처리 · 삭제를 할 수 있습니다.")
        return
    render_detail(selected)


# ---------- 등록·수정 폼 ----------
def render_form() -> None:
    mode = SS.get("employees_mode")
    original: dict | None = None
    if mode == "edit":
        eid = SS.get("emp_edit_id")
        original = SS.get("emp_original")
        if original is None or original.get("id") != eid:
            with st.spinner("직원 정보를 불러오는 중…"):
                res = api("GET", f"/employees/{eid}")
            if not res.ok:
                error_box(res, "emp-get")
                st.button("목록으로", icon=":material/arrow_back:", key="ef-back-err", on_click=back_to_list)
                return
            original = SS["emp_original"] = res.data
            _init_form(original)
    if FORM_PREFIX + "name" not in SS:  # 다른 페이지에 다녀오면 위젯 값이 지워지므로 다시 채운다
        _init_form(original)

    st.button("목록으로", icon=":material/arrow_back:", key="ef-back", type="tertiary", on_click=back_to_list)
    st.subheader("직원 정보 수정" if mode == "edit" else "직원 등록")
    errors_slot = st.container()  # 서버 422 문구는 폼 위에 모아서 보여 준다

    k = FORM_PREFIX
    freelancer = SS.get(k + "employment_type") == "freelancer"
    with st.container(border=True, key="ef-basic"):
        st.markdown("**기본 정보**")
        st.text_input("이름", key=k + "name", max_chars=30, placeholder="예: 김하늘", help=PII_HELP)
        st.segmented_control("고용 형태", list(EMPLOYMENT_TYPE_LABELS), format_func=EMPLOYMENT_TYPE_LABELS.get,
                             key=k + "employment_type", required=True)
        c1, c2 = st.columns(2)
        c1.date_input("입사일", key=k + "hire_date", min_value=DATE_MIN, max_value=DATE_MAX, format="YYYY-MM-DD")
        c2.date_input("퇴사일 (선택)", key=k + "termination_date", min_value=DATE_MIN, max_value=DATE_MAX,
                      format="YYYY-MM-DD", help="재직 중이면 비워 두세요.")
        if freelancer:
            st.caption("프리랜서는 월 보수액(세전)으로 등록합니다. 4대보험 대신 3.3%를 원천징수합니다.")
        else:
            st.segmented_control("임금 형태", list(WAGE_TYPE_LABELS), format_func=WAGE_TYPE_LABELS.get,
                                 key=k + "wage_type", required=True)
        hourly = not freelancer and SS.get(k + "wage_type") == "hourly"
        st.number_input("임금 금액(원)", key=k + "wage_amount", min_value=1, max_value=100_000_000,
                        step=10 if hourly else 10_000, format="%d")
        amount_text = won(SS.get(k + "wage_amount"))
        if hourly:
            st.caption(f"시급 {amount_text} · 월 환산은 소정근로시간 기준으로 계산합니다.")
        else:
            st.caption(f"{'월 보수' if freelancer else '월급'} {amount_text}")

    if not freelancer:
        with st.container(border=True, key="ef-work"):
            st.markdown("**근무**")
            st.pills("근무 요일", list(DAYS), selection_mode="multi", key=k + "work_days")
            st.checkbox("출퇴근 시간이 정해져 있음", key=k + "has_times")
            if SS.get(k + "has_times"):
                c1, c2, c3 = st.columns(3)
                c1.time_input("출근 시각", key=k + "start_time", step=600)
                c2.time_input("퇴근 시각", key=k + "end_time", step=600)
                c3.number_input("휴게 시간(분)", key=k + "break_minutes", min_value=0, max_value=1440, step=10)
            st.checkbox("주 소정근로시간 직접 입력", key=k + "weekly_hours_manual",
                        help="끄면 근무 요일·출퇴근 시간으로 자동 계산합니다.")
            if SS.get(k + "weekly_hours_manual"):
                st.number_input("주 소정근로시간", key=k + "weekly_hours", min_value=0.5, max_value=80.0, step=0.5)
            else:
                st.caption("주 소정근로시간은 근무 요일·출퇴근 시간으로 자동 계산합니다.")

        with st.container(border=True, key="ef-tax"):
            st.markdown("**급여·세무**")
            c1, c2 = st.columns(2)
            c1.number_input("공제대상가족 수(본인 포함)", key=k + "dependents", min_value=1, max_value=100, step=1)
            c2.number_input("자녀 수", key=k + "children", min_value=0, max_value=100, step=1,
                            help="8세 이상 20세 이하 자녀 (간이세액표 기준)")
            st.number_input("월 비과세액(원)", key=k + "nontaxable", min_value=0, max_value=100_000_000, step=10_000,
                            format="%d", disabled=hourly, help="식대 등. 월급제만 입력합니다.")

        with st.expander("계약서에 필요한 정보", icon=":material/description:"):
            st.text_input("근무 장소", key=k + "workplace", max_chars=100, help="비우면 사업장 주소를 씁니다. " + PII_HELP)
            st.text_input("업무 내용", key=k + "job_description", max_chars=100, help=PII_HELP)
            c1, c2 = st.columns(2)
            c1.number_input("급여 지급일(매월)", key=k + "pay_day", min_value=1, max_value=31, step=1,
                            placeholder="예: 10")
            c2.selectbox("주휴일", [None, *DAYS], key=k + "weekly_holiday",
                         format_func=lambda d: "선택 안 함" if d is None else f"{d}요일")
            st.segmented_control("계약 형태", list(CONTRACT_TYPE_LABELS), format_func=CONTRACT_TYPE_LABELS.get,
                                 key=k + "contract_type", required=True)
            if SS.get(k + "contract_type") == "fixed_term":
                st.date_input("계약 종료일", key=k + "end_date", min_value=DATE_MIN, max_value=DATE_MAX,
                              format="YYYY-MM-DD")
            st.text_input("임금 지급 방법", key=k + "pay_method", max_chars=100, help=PII_HELP)
            st.checkbox("4대보험 가입", key=k + "social_insurance")

    bottom_slot = st.container()  # 폼이 길어 위쪽 오류가 안 보일 수 있으므로 버튼 위에도 짧게 알린다
    with st.container(horizontal=True, gap="small", key="ef-actions"):
        st.button("변경 내용 저장" if mode == "edit" else "직원 등록", type="primary", icon=":material/check:",
                  key="ef-submit", disabled=is_busy(), on_click=start_action, args=(SAVE,))
        st.button("취소", key="ef-cancel", on_click=back_to_list, disabled=is_busy())

    # 지난 저장 시도의 결과 (잠금을 풀려고 새로 그린 뒤에도 폼 위·버튼 위에 남긴다)
    if result := SS.pop("ef_result", None):
        kind, value = result
        with errors_slot:
            if kind == "precheck":
                st.error("**입력값을 확인하세요**\n\n" + "\n".join(f"- {e}" for e in value), icon=":material/error:")
            elif value.status == 400:
                st.warning(value.error, icon=":material/info:")  # 데모 직원 수 상한 등
            else:
                error_box(value, "ef-save", FIELD_LABELS)
        bottom_slot.caption(":material/error: 저장하지 못했습니다. 위쪽 안내를 확인하세요.")

    if take_action(SAVE) is None:
        return
    try:
        body = form_to_employee(_form_values(), original)
        if errors := precheck_employee(body):
            SS["ef_result"] = ("precheck", errors)
        else:
            with st.spinner("저장하는 중…"):
                res = api("PUT", f"/employees/{original['id']}", json=body) if mode == "edit" and original \
                    else api("POST", "/employees", json=body)
            if res.ok:
                SS["emp_selected"] = res.data.get("id") if isinstance(res.data, dict) else None
                back_to_list()
                flash("저장했습니다.")
            else:
                SS["ef_result"] = ("api", res)
    finally:
        finish_action()
    st.rerun()


# ---------- 사업장 정보 ----------
LOOKUP_NOTICE = ("입력한 사업자번호는 국세청 공개 API(공공데이터포털) 조회에만 쓰이며 저장되지 않습니다. "
                 "신규 개업·변경은 1~2일 늦게 반영될 수 있습니다.")
LOOKUP_DEMO_NOTICE = "공개 데모에서는 샘플 번호만 조회됩니다: 000-00-00001(일반과세), 000-00-00002(간이과세), 000-00-00003(폐업)"


def lookup_business_number() -> None:
    """[조회] 콜백: 서버에 사업자번호를 보내 과세 유형을 채운다 (위젯을 그리기 전이라 bf_tax_type을 바꿀 수 있다).

    번호는 결과·저장 요청(bf_*)에 넣지 않는다. 실패해도 폼 값은 그대로 두고 직접 선택할 수 있다.
    """
    digits = re.sub(r"[\s-]", "", SS.get("bn_number") or "")
    if not re.fullmatch(r"\d{10}", digits):
        SS["bn_result"] = {"kind": "error", "messages": ["사업자번호는 숫자 10자리로 입력하세요."]}
        return
    res = api("POST", "/business/lookup", json={"business_number": digits})
    if not res.ok:
        server = res.data.get("error") if isinstance(res.data, dict) else None
        SS["bn_result"] = {"kind": "error", "messages": [server if isinstance(server, str) and server else res.error]}
        return
    data = res.data
    messages = [m for m in data.get("messages", []) if isinstance(m, str)]
    kind = "info"
    if data.get("result") == "found":
        new, old = data.get("tax_type"), SS.get("bf_tax_type")
        if new in TAX_TYPE_LABELS:
            if old in TAX_TYPE_LABELS and old != new:
                messages.append(f"과세 유형을 '{TAX_TYPE_LABELS[old]}'에서 '{TAX_TYPE_LABELS[new]}'로 바꿨습니다 (저장 전).")  # 두 값 모두 '자'로 끝남
            SS["bf_tax_type"] = new
            kind = "success"
        if data.get("business_state") in ("suspended", "closed"):
            kind = "warning"
    elif data.get("result") == "not_registered":
        kind = "warning"
    SS["bn_result"] = {"kind": kind, "messages": messages}


def render_lookup(demo: bool) -> None:
    """사업자번호로 과세 유형 채우기 (선택). 위젯 key는 bn_ (bf_는 저장 요청으로 가므로 쓰지 않는다)."""
    with st.container(key="bn-row", horizontal=True, gap="small", vertical_alignment="bottom"):
        st.text_input("사업자등록번호로 과세 유형 채우기 (선택)", key="bn_number", max_chars=12,
                      placeholder="000-00-00001" if demo else "123-45-67890")
        st.button("조회", icon=":material/search:", key="bn-lookup", disabled=is_busy(),
                  on_click=lookup_business_number)
    st.caption(LOOKUP_DEMO_NOTICE if demo else LOOKUP_NOTICE)
    if result := SS.pop("bn_result", None):
        text = "\n\n".join(result["messages"])
        icon = {"success": ":material/check_circle:", "warning": ":material/warning:",
                "error": ":material/error:"}.get(result["kind"], ":material/info:")
        getattr(st, result["kind"], st.info)(text, icon=icon)


def render_business(demo: bool = False) -> None:
    res = api("GET", "/business")
    if not res.ok:
        error_box(res, "business")
        return
    k = "bf_"
    if SS.get("bf_loaded") != res.data or k + "name" not in SS:
        for key, value in business_to_form(res.data).items():
            SS[k + key] = value
        SS["bf_loaded"] = res.data
    configured = bool(res.data.get("configured"))
    if not configured:
        st.info("사업장 정보를 등록하면 급여 계산(사업장 규모)과 근로계약서(사업주 이름·주소)에 쓰입니다.",
                icon=":material/storefront:")
    errors_slot = st.container()
    with st.container(border=True, key="bf-form"):
        st.text_input("사업장 이름", key=k + "name", max_chars=50, placeholder="예: 다온분식")
        st.text_input("주소", key=k + "address", max_chars=100, placeholder="예: 서울특별시 ○○구 ○○로 1")
        st.number_input("상시 근로자 수", key=k + "employee_count", min_value=0, max_value=100_000, step=1,
                        help="5인 미만 여부에 따라 연장·야간 가산수당, 연차 규정이 달라집니다.")
        render_lookup(demo)
        st.segmented_control("과세 유형", list(TAX_TYPE_LABELS), format_func=TAX_TYPE_LABELS.get,
                             key=k + "tax_type", required=True)
        if SS.get(k + "tax_type") == "simplified":
            st.selectbox("업종 (간이과세자)", [None, *INDUSTRY_LABELS], key=k + "industry",
                         format_func=lambda x: "선택 안 함" if x is None else industry_label(x))
        st.selectbox("사업장 규모 (고용보험 고용안정 요율)", list(COMPANY_SIZE_LABELS), key=k + "company_size",
                     format_func=COMPANY_SIZE_LABELS.get)
    st.button("사업장 정보 저장" if configured else "사업장 등록", type="primary", icon=":material/check:",
              key="bf-submit", disabled=is_busy(), on_click=start_action, args=(BUSINESS,))
    if result := SS.pop("bf_result", None):
        with errors_slot:
            if result == "noname":
                st.error("**입력값을 확인하세요**\n\n- 사업장 이름: 이름을 입력하세요.", icon=":material/error:")
            else:
                error_box(result, "bf-save", BUSINESS_FIELD_LABELS)
    if take_action(BUSINESS) is None:
        return
    try:
        body = form_to_business({key: SS.get(k + key) for key in BUSINESS_FIELD_LABELS})
        if not body["name"]:
            SS["bf_result"] = "noname"
        else:
            with st.spinner("저장하는 중…"):
                put = api("PUT", "/business", json=body)
            if put.ok:
                SS.pop("bf_loaded", None)
                flash("사업장 정보를 저장했습니다.")
            else:
                SS["bf_result"] = put
    finally:
        finish_action()
    st.rerun()


# ---------- 페이지 ----------
demo = page_header("직원 관리", "직원을 등록·수정하고 퇴사 처리합니다. 사업장 정보도 여기서 관리합니다.")
release_other_actions("employees-")
if msg := SS.pop("emp_flash", None):
    st.toast(msg, icon=":material/check_circle:")
if (eid := SS.pop("edit_employee_id", None)) is not None:  # 다른 페이지에서 "직원 정보 수정"으로 온 경우
    start_edit(eid)
if tab := SS.pop("employees_tab", None):
    SS["emp_tab"] = tab

tab_emp, tab_biz = st.tabs(["직원", "사업장 정보"], key="emp_tab", on_change="rerun")
with tab_emp:
    if tab_emp.open is not False:
        if SS.get("employees_mode") in ("add", "edit"):
            render_form()
        else:
            render_list(demo)
with tab_biz:
    if tab_biz.open:
        render_business(demo)
