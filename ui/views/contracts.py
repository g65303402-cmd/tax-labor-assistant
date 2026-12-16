"""계약서함 페이지 (3-1 단계에서는 준비 중 안내만. 3-2·3-3 단계에서 기능을 채운다)."""
import streamlit as st

from ui.components import empty_state, page_header

page_header("계약서함", "직원 정보로 근로계약서를 만들고 PDF·워드로 내려받습니다.")
empty_state(
    "contracts", ":material/description:",
    "**계약서 만들기·이력·PDF/워드 내려받기** 화면은 다음 단계에서 제공합니다. 그동안은 AI 상담에서 물어볼 수 있습니다.",
)
st.page_link("views/chat.py", label="AI 상담에서 물어보기", icon=":material/support_agent:")
