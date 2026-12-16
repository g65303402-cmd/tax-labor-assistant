"""대시보드 (기본 페이지). 3-1 단계: 사업장 등록 안내·직원 수 카드·시작 가이드.

급여 합계·다가오는 세무 기한·계약서 미작성 요약은 3-3 단계에서 채운다.
카드마다 따로 호출해 한 호출이 실패해도 나머지는 보인다 (페이지 전체 실패 금지).
"""
import streamlit as st

from ui.components import empty_state, error_box, page_header, stat_card
from ui.erp_helpers import count_active, kst_today
from ui.session import api


def go_business() -> None:
    """직원 관리의 사업장 정보 탭으로 이동한다."""
    st.session_state["employees_tab"] = "사업장 정보"


def go_add_employee() -> None:
    """직원 관리의 직원 추가 폼으로 이동한다."""
    st.session_state["employees_mode"] = "add"


page_header("대시보드", "직원·급여·세무 기한을 한눈에 봅니다.")

business = api("GET", "/business")
employees = api("GET", "/employees")

if business.ok and not business.data.get("configured"):
    with st.container(key="notice-business"):
        st.markdown("**:material/storefront: 사업장 정보를 먼저 등록하세요**")
        st.caption("사업장 이름·주소·근로자 수는 급여 계산(사업장 규모)과 근로계약서(사업주 정보)에 쓰입니다.")
        if st.button("사업장 등록", icon=":material/arrow_forward:", key="dash-business", on_click=go_business):
            st.switch_page("views/employees.py")

today = kst_today()
col1, col2, col3 = st.columns(3)
with col1:
    if employees.ok:
        rows = employees.data.get("employees", [])
        stat_card("active", "재직 직원", f"{count_active(rows, today)}명", f"전체 등록 {len(rows)}명")
    else:
        with st.container(key="stat-active-error"):
            error_box(employees, "dash-employees")
with col2:
    stat_card("labor", "이번 달 인건비", "준비 중", "급여대장 화면과 함께 제공합니다", muted=True)
with col3:
    stat_card("deadline", "다가오는 세무 기한", "준비 중", "세무 일정 화면과 함께 제공합니다", muted=True)

if employees.ok and not employees.data.get("employees"):
    st.subheader("시작하기")
    if empty_state(
        "dash-start", ":material/rocket_launch:",
        "① 사업장 등록 → ② 직원 등록 → ③ 급여 계산 순서로 시작하세요.",
        button="직원 추가", on_click=go_add_employee,
    ):
        st.switch_page("views/employees.py")

with st.container(key="dash-links", horizontal=True, gap="medium"):
    st.page_link("views/employees.py", label="직원 관리로", icon=":material/group:")
    st.page_link("views/chat.py", label="AI 상담에서 물어보기", icon=":material/support_agent:")
