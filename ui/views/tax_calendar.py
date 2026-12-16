"""세무 일정 페이지: POST /tools/tax_calendar 결과를 달별로 묶어 D-day와 함께 보여 준다.

- 조회 조건(과세 유형·직원/프리랜서 여부)은 사업장 정보와 재직 직원 유형으로 자동으로 채우고, 화면에서 고칠 수 있다
  (고친 값은 이 화면에만 쓰고 저장하지 않는다).
- 도구 안내(notes)는 그대로 보여 준다: 임시공휴일 미반영, 공휴일 목록 범위 밖, 과세 유형 모름.
- D-day는 KST 오늘 기준. 지난 기한은 목록에 넣지 않는다.
"""
import streamlit as st

from ui.components import empty_state, error_box, page_header, tax_event
from ui.erp_helpers import (
    TAX_CALENDAR_RANGES,
    TAX_TYPE_LABELS,
    group_events_by_month,
    kst_today,
    split_notes,
    tax_calendar_args,
    upcoming_events,
)
from ui.session import api

SS = st.session_state
TAX_TYPE_OPTIONS = ("general", "simplified", "unknown")
TAX_TYPE_TEXT = {**TAX_TYPE_LABELS, "unknown": "모름 (둘 다 보기)"}

page_header("세무 일정", "다가오는 신고·납부 기한을 날짜순으로 보여 줍니다.")

today = kst_today()
with st.spinner("사업장·직원 정보를 불러오는 중…"):
    business = api("GET", "/business")
    employees = api("GET", "/employees")

# 사업장·직원 정보로 정한 기본 조건 (위젯 값이 없을 때만 넣는다)
base = tax_calendar_args(business.data if business.ok else None,
                         employees.data.get("employees", []) if employees.ok else None, today=today)
SS.setdefault("tc_months", 3)
SS.setdefault("tc_tax_type", base.get("taxpayer_type", "unknown"))
SS.setdefault("tc_has_employees", base["has_employees"] if employees.ok else True)
SS.setdefault("tc_has_freelancers", base["has_freelancers"] if employees.ok else False)
SS.setdefault("tc_semiannual", False)


def reset_conditions() -> None:
    """조회 조건을 사업장 정보 기준으로 되돌린다."""
    for key in ("tc_months", "tc_tax_type", "tc_has_employees", "tc_has_freelancers", "tc_semiannual"):
        SS.pop(key, None)


with st.container(border=True, key="tc-conditions"):
    st.markdown("**조회 조건**")
    if business.ok and employees.ok:
        st.caption("사업장 정보(과세 유형)와 재직 직원 유형으로 채웠습니다. 바꾸면 이 화면에만 적용됩니다.")
    else:
        st.caption("사업장·직원 정보를 불러오지 못해 기본 조건으로 보여 줍니다. 아래에서 직접 고를 수 있습니다.")
    col1, col2 = st.columns(2)
    with col1:
        months = st.segmented_control(
            "몇 달 앞까지", TAX_CALENDAR_RANGES, format_func=lambda m: f"{m}개월", key="tc_months",
            selection_mode="single", required=True,
        )
    with col2:
        tax_type = st.selectbox("과세 유형", TAX_TYPE_OPTIONS, format_func=TAX_TYPE_TEXT.get, key="tc_tax_type")
    with st.container(horizontal=True, gap="medium", key="tc-toggles"):
        has_employees = st.toggle("직원·알바 있음", key="tc_has_employees")
        has_freelancers = st.toggle("프리랜서(3.3%) 있음", key="tc_has_freelancers")
        semiannual = st.toggle("원천세 반기 납부", key="tc_semiannual",
                               help="세무서에서 반기 납부 승인을 받은 경우만 켜세요 (상시 근로자 20명 이하)")
    st.button("사업장 정보 기준으로 되돌리기", key="tc-reset", icon=":material/restart_alt:", type="tertiary",
              on_click=reset_conditions)

args = tax_calendar_args(None, None, months_ahead=months or 3, today=today, taxpayer_type=tax_type,
                         has_employees=has_employees, has_freelancers=has_freelancers,
                         semiannual_withholding=semiannual)
with st.spinner("세무 기한을 불러오는 중…"):
    result = api("POST", "/tools/tax_calendar", json={"arguments": args}, long=True)

if not result.ok:
    error_box(result, "tc-calendar")
    st.stop()
data = result.data if isinstance(result.data, dict) else {}
if "error" in data:  # 도구가 인자 오류를 200으로 돌려준 경우
    st.error("세무 기한을 불러오지 못했습니다. 조회 조건을 바꿔 다시 시도하세요.", icon=":material/error:")
    st.stop()

events = upcoming_events(data.get("events"), today)
gap_notes, other_notes = split_notes(data.get("notes"))

st.markdown(f"**{data.get('from_date', '')} ~ {data.get('to_date', '')}** · 기한 {len(events)}건")
for note in gap_notes:  # 공휴일 목록 범위 밖 기한이 있으면 목록 위에 먼저 알린다
    st.info(note, icon=":material/event_busy:")

if not events:
    empty_state("tc-none", ":material/event_available:", "이 기간에 해당하는 기한이 없습니다.")
for label, items in group_events_by_month(events):
    with st.container(key=f"tc-month-{items[0]['date'][:7]}"):
        st.markdown(f"#### {label}")
        for i, event in enumerate(items):
            tax_event(event, f"tc-{event['date']}-{i}")

with st.container(key="tc-notes"):
    for note in other_notes:
        st.caption(f":material/info: {note}")
    if not any("공휴일" in n for n in other_notes):  # 도구 안내와 같은 말을 두 번 쓰지 않는다
        st.caption(":material/gavel: 기한이 토·일·공휴일이면 다음 날로 미룹니다 (국세기본법 제5조 ①). 참고용 안내입니다.")
st.page_link("views/chat.py", label="AI 상담에서 물어보기", icon=":material/support_agent:")
