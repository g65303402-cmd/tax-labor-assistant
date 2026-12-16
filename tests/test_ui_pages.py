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
    assert at.title[0].value == "사장님 세무·노무 비서"
    labels = {b.label for b in at.button}
    assert {"새 대화 시작", "주휴수당 계산", "근로계약서 만들기"} <= labels
