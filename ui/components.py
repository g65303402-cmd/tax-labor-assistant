"""여러 페이지가 함께 쓰는 화면 조각: 페이지 머리, 데모 배너, 숫자 카드, 빈 상태, 오류 상자, 계약서 문서.

스타일은 ui/style.css의 st-key-* 선택자로 입힌다 (Streamlit 내부 클래스 사용 금지).
"""
from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from app.documents import contract_filename, pdf_unsupported_chars, to_docx, to_pdf
from ui import session
from ui.api_client import ApiResult
from ui.erp_helpers import field_messages

DEMO_BANNER = (
    "공개 데모: 샘플(가상) 직원으로 체험합니다. 입력한 내용은 서버 메모리에만 잠시 있다가 사라집니다. "
    "실제 직원 정보는 넣지 마세요. 새로고침하면 데모 데이터가 처음 상태로 돌아갑니다."
)
LOCAL_CAPTION = ":material/lock: 이 컴퓨터에만 저장됩니다 (storage/business.db). 외부·AI 클라우드로 보내지 않습니다."
DISCLAIMER = (
    "답변과 계산은 법령과 계산 도구에 근거한 참고용 안내이며 법률 자문이 아닙니다. "
    "중요한 결정은 노무사·세무사와 한 번 더 확인하세요.\n\n"
    "주민등록번호·계좌번호 같은 민감한 개인정보는 입력하지 마세요."
)


def _retry() -> None:
    session._health.clear()


def page_header(title: str, description: str) -> bool:
    """ERP 페이지 머리: '2026년 기준' 배지 + 제목 + 설명 + 데모 배너(또는 로컬 저장 안내).

    서버에 연결하지 못하면 안내와 [다시 시도]를 보이고 페이지를 멈춘다. 데모면 True를 돌려준다.
    """
    st.badge("2026년 기준", icon=":material/calendar_month:", color="green")
    st.title(title)
    st.caption(description)
    demo = session.is_demo()
    if demo is None:
        with st.container(key="error-connect"):
            st.error(
                "API 서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인하고 다시 시도하세요.",
                icon=":material/cloud_off:",
            )
            st.button("다시 시도", icon=":material/refresh:", key="retry-connect", on_click=_retry)
        st.stop()
    if demo:
        with st.container(key="demo-banner", horizontal=True, gap="small"):
            st.markdown(f":material/science: {DEMO_BANNER}")
    else:
        st.caption(LOCAL_CAPTION)
    return bool(demo)


def stat_card(key: str, label: str, value: str, caption: str = "", muted: bool = False) -> None:
    """회색 면 숫자 카드 (라벨 → 큰 굵은 값 → 보조 설명). muted: 값이 아직 없을 때(준비 중·계산 전) 작게."""
    with st.container(key=f"stat-{'muted-' if muted else ''}{key}"):
        st.metric(label, value)
        if caption:
            st.caption(caption)


def empty_state(key: str, icon: str, text: str, button: str | None = None,
                on_click: Callable[[], None] | None = None, primary: bool = True) -> bool:
    """빈 상태 카드: 아이콘 + 한 줄 + 다음 행동 버튼 1개. 버튼이 눌렸으면 True."""
    with st.container(key=f"empty-{key}"):
        st.markdown(icon)  # 큰 회색 아이콘 (style.css)
        st.markdown(text)
        if button:
            return st.button(button, key=f"empty-btn-{key}", type="primary" if primary else "secondary",
                             on_click=on_click, icon=":material/add:")
    return False


def error_box(result: ApiResult, key: str, labels: dict[str, str] | None = None) -> None:
    """API 오류 표시. 429·503은 주의(회색) 안내, 422는 항목별 목록, 연결 실패·시간 초과는 [다시 시도] 포함."""
    if result.status == 422:
        lines = field_messages(result.fields, labels)
        body = "\n".join(f"- {line}" for line in lines) if lines else ""
        st.error(f"**입력값을 확인하세요**\n\n{body}".strip(), icon=":material/error:")
        return
    if result.soft:
        st.warning(result.error, icon=":material/hourglass_top:")
    else:
        st.error(result.error, icon=":material/error:")
    if result.kind in ("connect", "timeout") or result.status >= 500:
        st.button("다시 시도", icon=":material/refresh:", key=f"retry-{key}", on_click=_retry)


def sidebar_footer() -> None:
    """모든 페이지 공통 사이드바 하단 면책 문구."""
    with st.sidebar:
        st.caption(DISCLAIMER)


# ---------- 계약서 문서 (채팅·계약서함 공용) ----------
@st.cache_data(show_spinner=False, max_entries=32, ttl=3600)  # 이름이 든 파일을 오래 들고 있지 않게 (보안 감사)
def contract_pdf(markdown: str, title: str) -> bytes:
    """화면이 다시 그려질 때마다 PDF를 새로 만들지 않도록 같은 본문은 캐시한다."""
    return to_pdf(markdown, title)


@st.cache_data(show_spinner=False, max_entries=32, ttl=3600)  # 이름이 든 파일을 오래 들고 있지 않게 (보안 감사)
def contract_docx(markdown: str, title: str) -> bytes:
    """워드 파일도 같은 본문이면 캐시한 것을 쓴다."""
    return to_docx(markdown, title)


def render_documents(documents: list[dict], msg_index: int | str) -> None:
    """계약서 같은 문서는 LLM 답변과 따로, 도구가 만든 그대로 보여준다."""
    for i, doc in enumerate(documents):
        with st.container(border=True, key=f"document-{msg_index}-{i}"):
            st.markdown(doc["markdown"])
        name = contract_filename(doc["markdown"], doc["title"])
        pdf_col, docx_col = st.columns(2)
        # 변환이 실패해도 대화 화면 전체가 막히지 않게 버튼별로 따로 처리한다 (QA 지적)
        with pdf_col:
            try:
                st.download_button(
                    "PDF로 내려받기", contract_pdf(doc["markdown"], doc["title"]), file_name=f"{name}.pdf",
                    mime="application/pdf", key=f"doc-pdf-{msg_index}-{i}", type="primary", width="stretch",
                    icon=":material/picture_as_pdf:",
                )
            except Exception:  # noqa: BLE001 - 어떤 변환 오류든 화면은 계속 보여야 한다
                st.warning("PDF를 만들지 못했습니다. 워드 파일로 내려받아 주세요.")
        with docx_col:
            try:
                st.download_button(
                    "워드로 내려받기", contract_docx(doc["markdown"], doc["title"]), file_name=f"{name}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    key=f"doc-docx-{msg_index}-{i}", width="stretch", icon=":material/edit_document:",
                )
            except Exception:  # noqa: BLE001
                st.warning("워드 파일을 만들지 못했습니다.")
        if missing := pdf_unsupported_chars(doc["markdown"]):
            st.caption(
                f"PDF 글꼴에 없는 글자({' '.join(missing[:5])})는 PDF에서 '?'로 표시됩니다. 워드 파일에는 그대로 들어갑니다."
            )
