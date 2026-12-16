"""세무 일정 페이지 (3-1 단계에서는 준비 중 안내만. 3-2·3-3 단계에서 기능을 채운다)."""
import streamlit as st

from ui.components import empty_state, page_header

page_header("세무 일정", "다가오는 신고·납부 기한을 날짜순으로 보여 줍니다.")
empty_state(
    "tax_calendar", ":material/event:",
    "**원천세·부가세·종합소득세 기한 목록** 화면은 다음 단계에서 제공합니다. 그동안은 AI 상담에서 물어볼 수 있습니다.",
)
st.page_link("views/chat.py", label="AI 상담에서 물어보기", icon=":material/support_agent:")
