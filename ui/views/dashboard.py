"""대시보드 (기본 페이지): 숫자 카드 4개(재직 직원·이번 달 인건비·계약서 미작성·미확정 급여) + 다가오는 세무 기한 3건 + 계약서 미작성 직원.

- 카드마다 따로 호출·표시해 한 호출이 실패해도 나머지는 보인다 (페이지 전체 실패 금지).
- 금액은 서버 급여 합계(totals.labor_cost·net_pay)를 그대로 쓰고 UI가 다시 계산하지 않는다.
- '오늘'은 KST. 2027년 이후에는 2026년 12월 기준으로 보여 준다 (급여 계산 범위 2026-03~12).
"""
import streamlit as st

from ui.components import empty_state, error_box, page_header, stat_card, tax_event
from ui.erp_helpers import (
    count_active,
    default_payroll_month,
    employees_without_contract,
    kst_today,
    month_label,
    payroll_months_until,
    tax_calendar_args,
    unfinalized_months,
    upcoming_events,
    won,
)
from ui.session import api

SS = st.session_state


def go_business() -> None:
    """직원 관리의 사업장 정보 탭으로 이동한다."""
    SS["employees_tab"] = "사업장 정보"


def go_add_employee() -> None:
    """직원 관리의 직원 추가 폼으로 이동한다."""
    SS["employees_mode"] = "add"


def go_payroll(year_month: str) -> None:
    """급여대장에서 이 달을 골라 둔다."""
    SS.pop("pay_month", None)
    SS["pay_month_saved"] = year_month


def go_contract(employee_id: int) -> None:
    """계약서함에서 이 직원을 골라 둔다."""
    SS.pop("ct_emp", None)
    SS["ct_emp_saved"] = employee_id


# 첫 방문 안내 (공개 데모 전용): 샘플 장부를 어떤 순서로 보면 되는지 알려 준다. 닫으면 이 세션에서는 다시 안 보인다
TOUR_STEPS = [
    ("views/payroll.py", "급여대장", ":material/payments:",
     "지난달까지의 급여는 확정돼 있어요. 이번 달 급여를 직접 계산하고 확정해 보세요."),
    ("views/contracts.py", "계약서함", ":material/description:",
     "샘플 김하늘의 근로계약서를 PDF·워드로 내려받아 보세요."),
    ("views/employees.py", "직원 관리", ":material/group:",
     "직원을 추가하거나 월급을 바꾸면 급여·계약서 계산에 바로 쓰여요."),
    ("views/chat.py", "AI 상담", ":material/support_agent:",
     "주휴수당·최저임금·실수령액을 물어보세요. 법 조문 근거와 함께 답합니다."),
]


def close_tour() -> None:
    """첫 방문 안내를 닫는다 (새로고침하면 데모가 처음 상태로 돌아가므로 다시 보인다)."""
    SS["tour_closed"] = True


demo = page_header("대시보드", "직원·급여·세무 기한을 한눈에 봅니다.")
if demo and not SS.get("tour_closed"):
    with st.container(key="demo-tour"):
        st.markdown("**:material/explore: 처음 오셨나요? 샘플 사업장으로 이 순서대로 둘러보세요**")
        for number, (page, label, icon, caption) in enumerate(TOUR_STEPS, start=1):
            with st.container(key=f"tour-step-{number}", horizontal=True, gap="small"):
                st.page_link(page, label=f"{number}. {label}", icon=icon)
                st.caption(caption)
        st.button("안내 닫기", icon=":material/close:", key="tour-close", on_click=close_tour)

today = kst_today()
this_month = default_payroll_month(today)
out_of_range = today.strftime("%Y-%m") != this_month  # 2026-03 이전·2027년 이후

with st.spinner("대시보드를 불러오는 중…"):
    business = api("GET", "/business")
    employees = api("GET", "/employees")
    contracts = api("GET", "/contracts")
    payrolls = {ym: api("GET", f"/payroll/{ym}") for ym in payroll_months_until(today)}

if business.ok and not business.data.get("configured"):
    with st.container(key="notice-business"):
        st.markdown("**:material/storefront: 사업장 정보를 먼저 등록하세요**")
        st.caption("사업장 이름·주소·근로자 수는 급여 계산(사업장 규모)과 근로계약서(사업주 정보)에 쓰입니다.")
        if st.button("사업장 등록", icon=":material/arrow_forward:", key="dash-business", on_click=go_business):
            st.switch_page("views/employees.py")

rows = employees.data.get("employees", []) if employees.ok else []
missing = employees_without_contract(rows, contracts.data.get("contracts", []), today) if (
    employees.ok and contracts.ok) else []

# ---------- 숫자 카드 4개 ----------
c1, c2, c3, c4 = st.columns([1, 1.3, 1, 1])  # 금액 카드는 긴 숫자가 크게 보이도록 조금 넓게
with c1:
    if employees.ok:
        stat_card("active", "재직 직원", f"{count_active(rows, today)}명", f"전체 등록 {len(rows)}명")
    else:
        with st.container(key="stat-err-active"):
            st.markdown("**재직 직원**")
            error_box(employees, "dash-employees")
with c2:
    current = payrolls.get(this_month)
    label = f"{month_label(this_month)} 인건비" if out_of_range else "이번 달 인건비"
    if current is None or not current.ok:
        with st.container(key="stat-err-labor"):
            st.markdown(f"**{label}**")
            if current is not None:
                error_box(current, "dash-payroll")
    elif current.data.get("status") in ("draft", "finalized") and current.data.get("totals"):
        totals = current.data["totals"]
        state = "확정" if current.data["status"] == "finalized" else "미확정"
        card = stat_card("labor", label, won(totals.get("labor_cost")),
                         f"실수령 합계 {won(totals.get('net_pay'))} · {state}")
        if out_of_range:
            with card:
                st.caption("2026년 3월~12월만 계산합니다")
    else:
        card = stat_card("labor", label, "계산 전", "지급액 + 사업주 4대보험", muted=True)
        with card:
            st.page_link("views/payroll.py", label="급여 계산하기", icon=":material/arrow_forward:")
with c3:
    if employees.ok and contracts.ok:
        stat_card("contract", "계약서 미작성", f"{len(missing)}명", "재직 중인 직원·알바 기준")
    else:
        with st.container(key="stat-err-contract"):
            st.markdown("**계약서 미작성**")
            error_box(contracts if employees.ok else employees, "dash-contracts")
with c4:
    failed = [r for r in payrolls.values() if not r.ok]
    if failed:
        with st.container(key="stat-err-draft"):
            st.markdown("**미확정 급여**")
            error_box(failed[0], "dash-drafts")
    else:
        drafts = unfinalized_months([r.data for r in payrolls.values()])
        if drafts:
            card = stat_card("draft", "미확정 급여", f"{len(drafts)}개월",
                             ", ".join(month_label(ym).replace("2026년 ", "") for ym in drafts))
            with card:
                if st.button("확정하러 가기", key="dash-drafts-go", icon=":material/arrow_forward:", type="tertiary",
                             on_click=go_payroll, args=(drafts[0],)):
                    st.switch_page("views/payroll.py")
        else:
            calculated = any(r.data.get("status") == "finalized" for r in payrolls.values())
            stat_card("draft", "미확정 급여", "없음",
                      "계산한 달은 모두 확정했습니다" if calculated else "아직 계산한 달이 없습니다", muted=True)

# 직원이 없으면 시작 가이드를 먼저 보인다
if employees.ok and not rows:
    st.subheader("시작하기")
    if empty_state(
        "dash-start", ":material/rocket_launch:",
        "① 사업장 등록 → ② 직원 등록 → ③ 급여 계산 순서로 시작하세요.",
        button="직원 추가", on_click=go_add_employee,
    ):
        st.switch_page("views/employees.py")

# ---------- 다가오는 세무 기한 · 계약서 미작성 직원 ----------
left, right = st.columns([3, 2], gap="medium")
with left, st.container(key="panel-deadlines"):
    st.markdown("**:material/event: 다가오는 세무 기한**")
    args = tax_calendar_args(business.data if business.ok else None, rows if employees.ok else None,
                             months_ahead=2, today=today)
    if not employees.ok:
        args.pop("has_employees", None)  # 직원 목록을 못 읽으면 도구 기본값(직원 있음)을 쓴다
        args.pop("has_freelancers", None)
    calendar = api("POST", "/tools/tax_calendar", json={"arguments": args}, long=True)
    if calendar.ok and isinstance(calendar.data, dict) and "error" not in calendar.data:
        events = upcoming_events(calendar.data.get("events"), today, limit=3)
        if events:
            for i, event in enumerate(events):
                tax_event(event, f"dash-{i}", show_basis=False)
        else:
            st.caption("앞으로 2개월 안에 해당하는 기한이 없습니다.")
    else:
        if calendar.ok:  # 도구가 인자 오류를 200으로 돌려준 경우
            st.error("세무 기한을 불러오지 못했습니다.", icon=":material/error:")
        else:
            error_box(calendar, "dash-calendar")
    st.page_link("views/tax_calendar.py", label="세무 일정 전체 보기", icon=":material/arrow_forward:")

with right, st.container(key="panel-contracts"):
    st.markdown("**:material/description: 계약서 미작성 직원**")
    if not (employees.ok and contracts.ok):
        st.caption("직원·계약서 목록을 불러오지 못했습니다. 위 카드의 [다시 시도]를 누르세요.")
    elif not missing:
        st.caption("재직 중인 직원·알바는 모두 계약서가 있습니다." if rows else "등록된 직원이 없습니다.")
    else:
        for e in missing[:5]:
            with st.container(key=f"dash-missing-{e['id']}", horizontal=True, vertical_alignment="center",
                              gap="small"):
                st.markdown(f"{e.get('name', '')}")
                if st.button("계약서 만들기", key=f"dash-ct-{e['id']}", icon=":material/note_add:",
                             on_click=go_contract, args=(e["id"],), type="tertiary"):
                    st.switch_page("views/contracts.py")
        if len(missing) > 5:
            st.caption(f"외 {len(missing) - 5}명")

with st.container(key="dash-links", horizontal=True, gap="medium"):
    st.page_link("views/employees.py", label="직원 관리로", icon=":material/group:")
    st.page_link("views/chat.py", label="AI 상담에서 물어보기", icon=":material/support_agent:")
