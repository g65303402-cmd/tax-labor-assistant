"""진입점. 실행: uv run streamlit run ui/streamlit_app.py

페이지 설정·style.css 주입·데모 세션 id 준비·6개 메뉴(st.navigation) 선언만 한다. 각 화면은 ui/views/에 있다.
디자인 방향은 "모던 장부"다. 색·글꼴은 .streamlit/config.toml의 [theme], 테마로 안 되는 부분은 ui/style.css에서 정한다.
"""
import sys
from pathlib import Path

import streamlit as st

# streamlit은 ui/ 폴더만 불러오기 경로에 넣으므로, ui·app 패키지를 쓰려고 프로젝트 루트를 추가한다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ui.components import sidebar_footer
from ui.session import session_id

STYLE_PATH = Path(__file__).resolve().parent / "style.css"

st.set_page_config(page_title="사장님 세무·노무 비서", page_icon=":material/receipt_long:", layout="wide")
# 테마로 표현할 수 없는 카드·칩·모바일 배치는 style.css 한 곳에서만 불러온다 (data-testid·st-key 선택자만 사용)
st.html(f"<style>{STYLE_PATH.read_text(encoding='utf-8')}</style>")

session_id()  # 데모 세션 id는 Streamlit 서버가 만들어 서버 메모리에만 둔다 (로컬 모드에서는 보내지 않음)

# 메뉴 6개 (순서·이름 고정). Streamlit 자동 pages/ 폴더 대신 ui/views/를 쓴다
pg = st.navigation(
    [
        st.Page("views/dashboard.py", title="대시보드", icon=":material/dashboard:", default=True),
        st.Page("views/employees.py", title="직원 관리", icon=":material/group:", url_path="employees"),
        st.Page("views/payroll.py", title="급여대장", icon=":material/payments:", url_path="payroll"),
        st.Page("views/contracts.py", title="계약서함", icon=":material/description:", url_path="contracts"),
        st.Page("views/tax_calendar.py", title="세무 일정", icon=":material/event:", url_path="tax-calendar"),
        st.Page("views/chat.py", title="AI 상담", icon=":material/support_agent:", url_path="chat"),
    ],
    position="sidebar",
)
try:
    pg.run()
finally:
    sidebar_footer()  # 모든 페이지 공통 면책 문구 (사이드바 맨 아래). 페이지가 st.stop()으로 멈춰도 보인다
