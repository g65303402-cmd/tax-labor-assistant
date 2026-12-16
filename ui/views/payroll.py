"""급여대장 페이지: 월 선택 → 계산(draft) → 확정(월 직접 입력 확인) → CSV 내려받기.

- 금액은 서버 값을 그대로 보여 준다 (UI가 다시 계산하지 않음. 공제 합계만 행 합).
- 확정은 되돌릴 수 없어 대화상자에서 확정할 달을 직접 입력해야 버튼이 켜지고, 누르기 직전에 GET으로 최신 값을 다시 읽는다.
- 계산·확정 버튼은 요청 중 비활성 (ui.session.start_action/take_action).
직원 데이터는 HTTP API로만 다룬다. 로그·토스트에 이름·금액을 넣지 않는다.
"""
from __future__ import annotations

import streamlit as st

from ui.components import empty_state, error_box, page_header, stat_card
from ui.erp_helpers import (
    PAYROLL_MONTHS,
    PAYROLL_STATUS_LABELS,
    STALE_MESSAGE,
    confirm_month_ok,
    default_payroll_month,
    finalize_conflict_kind,
    infer_skipped,
    is_payroll_month,
    month_label,
    payroll_csv,
    payroll_detail_lines,
    payroll_filename,
    payroll_table_rows,
    payroll_totals,
    skipped_rows,
    stat_size,
    won,
)
from ui.session import (
    api,
    cancel_action,
    finish_action,
    is_busy,
    pending_action,
    release_other_actions,
    start_action,
    take_action,
)

SS = st.session_state
CALC, FINALIZE = "payroll-calc", "payroll-finalize"
STATUS_ICONS = {"none": ":material/hourglass_empty:", "draft": ":material/edit_note:", "finalized": ":material/lock:"}
MONEY_COLUMNS = ("지급액", "공제 합계", "실수령액", "4대보험", "소득세", "지방소득세", "사업주 4대보험")


def flash(message: str, kind: str = "ok") -> None:
    """다음 실행에서 한 번 보여 줄 안내 (ok: 토스트, info: 회색 안내)."""
    SS["pay_flash"] = (kind, message)


def keep_month() -> None:
    """다른 페이지에 다녀와도 고른 달을 유지한다 (위젯 값은 페이지를 떠나면 지워진다)."""
    SS["pay_month_saved"] = SS.get("pay_month")


def go_employees() -> None:
    SS["employees_tab"] = "직원"


def go_business() -> None:
    SS["employees_tab"] = "사업장 정보"


def go_edit(employee_id: int) -> None:
    SS["employees_tab"] = "직원"
    SS["edit_employee_id"] = employee_id


# ---------- 계산 ----------
def run_calculate(year_month: str, n_employees: int) -> None:
    """POST /payroll/{ym}/calculate. 결과의 skipped는 GET에 없으므로 세션에 달별로 둔다."""
    with st.spinner(f"{n_employees}명의 급여를 계산하는 중…"):
        res = api("POST", f"/payroll/{year_month}/calculate", long=True)
    if res.ok:
        SS.setdefault("pay_skipped", {})[year_month] = res.data.get("skipped") or []
        flash("급여를 계산했습니다. 금액을 확인한 뒤 확정하세요.")
    elif res.status == 409:
        flash("이미 확정된 달입니다. 확정된 달은 다시 계산하지 않습니다.", "info")
    else:
        SS["pay_error"] = res


# ---------- 확정 대화상자 ----------
def _same_amounts(a: dict | None, b: dict | None) -> bool:
    """두 GET 응답의 확정 대상(상태·행·합계)이 같은지."""
    def key(p: dict | None) -> tuple:
        p = p or {}
        rows = tuple((r.get("employee_id"), r.get("net_pay"), r.get("gross_pay"), r.get("employer_insurance"))
                     for r in p.get("rows") or [])
        return p.get("status"), rows, tuple(sorted((p.get("totals") or {}).items()))
    return key(a) == key(b)


def _finalize(state: dict, year_month: str) -> None:
    """확정 직전 최신 값 확인 → POST finalize. 결과에 따라 대화상자를 닫거나(전체 새로고침) 안에서 안내한다."""
    with st.spinner("최신 값을 확인하는 중…"):
        latest = api("GET", f"/payroll/{year_month}")
    if not latest.ok:
        state["error"] = latest
        return
    if latest.data.get("status") == "finalized":
        SS.pop("pay_fin", None)
        flash("이미 확정된 달입니다. 화면을 새로 불러왔습니다.", "info")
        st.rerun()
    if not _same_amounts(latest.data, state.get("fresh")):
        state["fresh"] = latest.data
        state["notice"] = "그 사이 값이 바뀌어 최신 값으로 다시 보여 드립니다. 확인한 뒤 다시 누르세요."
        return
    with st.spinner("확정하는 중…"):
        res = api("POST", f"/payroll/{year_month}/finalize", json={"confirm": True})
    if res.ok:
        SS.pop("pay_fin", None)
        flash(f"{month_label(year_month)} 급여를 확정했습니다.")
        st.rerun()
    if res.status == 409:
        kind = finalize_conflict_kind(res.error)
        if kind == "finalized":
            SS.pop("pay_fin", None)
            flash("이미 확정된 달입니다. 화면을 새로 불러왔습니다.", "info")
            st.rerun()
        state["conflict"] = res.error if kind == "stale" else None
        if kind != "stale":
            state["error"] = res
        return
    state["error"] = res  # 400(계산 전)은 서버 문구 "…먼저 계산하세요."를 그대로 보여 준다


def open_finalize(year_month: str) -> None:
    """[확정하기] 콜백: 대화상자 상태를 새로 만든다 (입력 칸도 비운다)."""
    SS["pay_fin"] = {"ym": year_month}
    SS.pop(f"pay_fin_typed_{year_month}", None)


def close_finalize() -> None:
    """대화상자를 X·바깥 클릭으로 닫으면 상태를 지워 다시 열리지 않게 한다. 아무것도 확정하지 않는다."""
    SS.pop("pay_fin", None)


def show_finalize(year_month: str) -> None:
    """상태가 있는 동안 확정 대화상자를 보인다. 제목에 확정할 달을 넣으려고 그릴 때마다 만든다."""

    @st.dialog(f"{year_month} 급여를 확정할까요?", width="small", on_dismiss=close_finalize)
    def finalize_dialog() -> None:
        state = SS.get("pay_fin")
        if not state or state.get("ym") != year_month:
            return
        if state.get("fresh") is None:  # 대화상자를 열 때 표시값이 최신인지 한 번 더 읽는다
            with st.spinner("최신 값을 확인하는 중…"):
                res = api("GET", f"/payroll/{year_month}")
            if not res.ok:
                error_box(res, "fin-get")
                return
            state["fresh"] = res.data
        fresh = state["fresh"]
        status = fresh.get("status")
        if status != "draft":
            if status == "finalized":
                st.info("이미 확정된 달입니다.", icon=":material/lock:")
            else:
                st.warning("먼저 계산하세요. 계산한 뒤에 확정할 수 있습니다.", icon=":material/calculate:")
            if st.button("닫기", key="fin-close"):
                SS.pop("pay_fin", None)
                st.rerun()
            return

        totals = payroll_totals(fresh) or {}
        st.markdown(f"대상 **{totals.get('count', 0)}명** · {month_label(year_month)}")
        net, labor = won(totals.get("net_pay")), won(totals.get("labor_cost"))
        size = stat_size(max(net, labor, key=len))
        c1, c2 = st.columns(2)
        with c1:
            stat_card("fin-net", "실수령 합계", net, "직원에게 보내는 금액", size=size)
        with c2:
            stat_card("fin-labor", "인건비 합계", labor, "지급액 + 사업주 4대보험", size=size)
        if notice := state.pop("notice", None):
            st.info(notice, icon=":material/sync:")
        st.warning(
            "**확정하면 취소하거나 다시 계산할 수 없습니다.** 이후 요율·간이세액표가 바뀌어도 이 달 값은 그대로 보존됩니다.",
            icon=":material/warning:",
        )
        if state.get("error"):
            error_box(state.pop("error"), "fin")
        if state.get("conflict"):
            st.error(state["conflict"] or STALE_MESSAGE, icon=":material/sync_problem:")
            st.caption("확정하지 않았습니다. 바뀐 직원 정보로 다시 계산한 뒤 확정하세요.")
            if st.button("다시 계산", icon=":material/calculate:", key="fin-recalc", disabled=is_busy()):
                SS.pop("pay_fin", None)
                start_action(CALC, {"ym": year_month})
                st.rerun()
            return

        typed = st.text_input(
            f"확인을 위해 확정할 달을 그대로 입력하세요: **{year_month}**", key=f"pay_fin_typed_{year_month}",
            placeholder=year_month, max_chars=7, help="입력한 뒤 Enter를 누르면 [확정] 버튼이 켜집니다.",
        )
        ok = confirm_month_ok(typed, year_month)
        if typed and not ok:
            st.caption(f":material/error: 입력한 값이 {year_month}와 다릅니다. 띄어쓰기 없이 똑같이 입력하세요.")
        with st.container(horizontal=True, gap="small", key="fin-actions"):
            st.button("확정", icon=":material/lock:", key="fin-confirm", disabled=not ok or is_busy(),
                      on_click=start_action, args=(FINALIZE, {"ym": year_month}))
            if st.button("취소", key="fin-cancel", disabled=is_busy()):
                SS.pop("pay_fin", None)
                st.rerun()
        if (payload := take_action(FINALIZE)) is not None:
            try:
                if payload.get("ym") == year_month and ok:
                    _finalize(state, year_month)
            finally:
                finish_action()
            st.rerun()  # 상태가 남아 있으면 대화상자가 다시 열려 결과(409 안내 등)를 보여 준다

    finalize_dialog()


# ---------- 화면 조각 ----------
def render_status(status: str) -> None:
    label = PAYROLL_STATUS_LABELS.get(status, status)
    st.badge(label, icon=STATUS_ICONS.get(status), color="green" if status == "finalized" else "gray")


def render_totals(totals: dict) -> None:
    cols = st.columns(4)
    cards = (
        ("net", "실수령 합계", won(totals["net_pay"]), f"{totals['count']}명"),
        ("deduction", "공제 합계", won(totals["deduction"]), "4대보험·소득세·지방소득세"),
        ("employer", "사업주 4대보험", won(totals["employer_insurance"]), "사장님 부담분"),
        ("labor", "인건비 합계", won(totals["labor_cost"]), "지급액 + 사업주 4대보험"),
    )
    size = stat_size(max((c[2] for c in cards), key=len))  # 한 줄 카드의 숫자 크기를 가장 긴 값에 맞춘다
    for col, (key, label, value, caption) in zip(cols, cards, strict=True):
        with col:
            stat_card(f"pay-{key}", label, value, caption, size=size)


def render_table(rows: list[dict]) -> None:
    st.dataframe(
        payroll_table_rows(rows), hide_index=True, key="pay_table",
        # 모바일(390px)에서도 핵심 4열(이름·지급액·공제·실수령)이 먼저 보이고, 나머지는 표 안에서 옆으로 넘긴다
        column_order=("이름", "지급액", "공제 합계", "실수령액", "4대보험", "소득세", "지방소득세", "사업주 4대보험", "유형"),
        column_config={
            "이름": st.column_config.TextColumn(width="small"),
            **{c: st.column_config.TextColumn(alignment="right") for c in MONEY_COLUMNS},
            "유형": st.column_config.TextColumn(width="small"),
        },
    )


def render_details(rows: list[dict]) -> None:
    st.markdown("**직원별 계산 근거**")
    for r in rows:
        name = r.get("employee_name") or "(삭제된 직원)"
        with st.expander(f"{name} · 실수령 {won(r.get('net_pay'))}", icon=":material/receipt_long:"):
            st.markdown("\n".join(f"- {line}" for line in payroll_detail_lines(r)))
            for note in r.get("notes") or []:
                st.caption(f":material/info: {note}")


def render_skipped(items: list[dict]) -> None:
    if not items:
        return
    with st.container(key="notice-pay-skipped"):
        st.markdown(f"**이번 달 계산하지 않은 직원 {len(items)}명**")
        for item in items:
            st.markdown(f"- {item['name']} · {item['reason']}")
            if item["reason"] == "계산 오류" and st.button(
                "직원 정보를 확인하세요 → 직원 관리로", key=f"pay-skip-edit-{item['employee_id']}",
                icon=":material/edit:", type="tertiary", on_click=go_edit, args=(item["employee_id"],),
            ):
                st.switch_page("views/employees.py")


# ---------- 페이지 ----------
page_header("급여대장", "월별 급여를 계산·확정하고 CSV로 내려받습니다.")
release_other_actions("payroll-")
if pending_action(FINALIZE) is not None and not SS.get("pay_fin"):  # 확정은 대화상자 안에서만 (닫혔으면 버린다)
    cancel_action()
if flash_msg := SS.pop("pay_flash", None):
    kind, text = flash_msg
    if kind == "ok":
        st.toast(text, icon=":material/check_circle:")
    else:
        st.info(text, icon=":material/info:")

if not is_payroll_month(SS.get("pay_month")):
    saved = SS.get("pay_month_saved")
    SS["pay_month"] = saved if is_payroll_month(saved) else default_payroll_month()

with st.container(horizontal=True, vertical_alignment="bottom", gap="small", key="pay-toolbar"):
    year_month = st.selectbox("급여 월", PAYROLL_MONTHS, format_func=month_label, key="pay_month",
                              on_change=keep_month, disabled=is_busy(), width=200,
                              help="2026년 3월~12월 (간이세액표 적용 기간, 2026년 기준)")
    status_slot = st.container(width="content")

with st.spinner("급여대장을 불러오는 중…"):
    employees_res = api("GET", "/employees")
    payroll_res = api("GET", f"/payroll/{year_month}")
if not employees_res.ok or not payroll_res.ok:
    error_box(employees_res if not employees_res.ok else payroll_res, "payroll")
    st.stop()

employees: list[dict] = employees_res.data.get("employees", [])
payroll: dict = payroll_res.data
status: str = payroll.get("status") or "none"
rows: list[dict] = payroll.get("rows") or []
with status_slot:
    render_status(status)

if err := SS.pop("pay_error", None):
    if err.status == 400:
        st.warning(err.error, icon=":material/info:")
    else:
        error_box(err, "pay-action")

business = api("GET", "/business")
if business.ok and not business.data.get("configured") and status != "finalized":
    with st.container(key="notice-pay-business"):
        st.markdown("**:material/storefront: 사업장 정보가 아직 없습니다**")
        st.caption("사업장 규모를 모르면 고용보험은 '150인 미만' 요율로 계산합니다. 사업장 정보를 등록하면 정확해집니다.")
        if st.button("사업장 등록", icon=":material/arrow_forward:", key="pay-business", on_click=go_business):
            st.switch_page("views/employees.py")

if not employees and status == "none":
    if empty_state("payroll-noemp", ":material/group_add:",
                   "먼저 직원을 등록하세요. 등록한 직원으로 월 급여를 계산합니다.",
                   button="직원 관리로", on_click=go_employees, button_icon=":material/arrow_forward:"):
        st.switch_page("views/employees.py")
    st.stop()

busy = is_busy()
if status == "none":
    empty_state(
        "payroll-none", ":material/calculate:",
        f"{month_label(year_month)} 급여를 아직 계산하지 않았습니다. 등록된 직원 {len(employees)}명을 기준으로 계산합니다.",
        button="급여 계산", on_click=start_action, args=(CALC, {"ym": year_month}), disabled=busy,
        button_icon=":material/calculate:",
    )
elif status == "draft":
    with st.container(horizontal=True, gap="small", key="pay-actions"):
        st.button("다시 계산", icon=":material/refresh:", key="pay-recalc", disabled=busy,
                  on_click=start_action, args=(CALC, {"ym": year_month}))
        st.button("확정하기", icon=":material/lock:", key="pay-finalize-open", disabled=busy, type="primary",
                  on_click=open_finalize, args=(year_month,))
        st.download_button("CSV 내려받기 (미확정)", payroll_csv(payroll), file_name=payroll_filename(year_month, status),
                           mime="text/csv", key="pay-csv", icon=":material/download:", on_click="ignore")
    st.caption(":material/edit_note: 아직 확정하지 않은 값입니다. 직원 정보를 고쳤다면 다시 계산하세요.")
else:
    finalized_at = next((r.get("finalized_at") for r in rows if r.get("finalized_at")), None)
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="pay-actions"):
        st.download_button("CSV 내려받기", payroll_csv(payroll), file_name=payroll_filename(year_month, status),
                           mime="text/csv", key="pay-csv", type="primary", icon=":material/download:",
                           on_click="ignore")
        st.caption(":material/lock: 확정된 달은 다시 계산하지 않습니다"
                   + (f" · 확정 {str(finalized_at)[:16].replace('T', ' ')}" if finalized_at else ""))

if status == "draft" and (SS.get("pay_fin") or {}).get("ym") == year_month:
    show_finalize(year_month)
elif SS.get("pay_fin") and not is_busy():
    close_finalize()  # 달을 바꿨거나 이미 확정된 달이면 대화상자 상태를 버린다

if (payload := take_action(CALC)) is not None:
    try:
        target = payload.get("ym")
        if is_payroll_month(target):
            run_calculate(target, len(employees))
    finally:
        finish_action()
    st.rerun()

if totals := payroll_totals(payroll):
    render_totals(totals)
    render_table(rows)

if status == "draft":
    server_skipped = (SS.get("pay_skipped") or {}).get(year_month)
    render_skipped(skipped_rows(server_skipped, employees) if server_skipped is not None
                   else infer_skipped(employees, rows, year_month))

if rows:
    render_details(rows)

basis = payroll.get("basis_label") or "2026년 기준"
table_from = payroll.get("table_effective_from")
st.caption(
    f":material/info: {basis}"
    + (f" · 간이세액표 적용일 {table_from}" if table_from else "")
    + " · 입사월·퇴사월은 일할 계산하지 않습니다"
)
