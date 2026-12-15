"""채팅 UI. 실행: uv run streamlit run ui/streamlit_app.py

디자인 방향은 "신뢰감 있는 업무용"이다. 색·글꼴은 .streamlit/config.toml의 [theme]에서 정한다.
"""
import os
import sys
from pathlib import Path

import httpx
import streamlit as st

# streamlit은 ui/ 폴더만 불러오기 경로에 넣으므로, 계약서 PDF·워드 변환(app/documents.py)을 쓰려고 프로젝트 루트를 추가한다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.documents import contract_filename, pdf_unsupported_chars, to_docx, to_pdf

API_URL = os.getenv("API_URL", "http://localhost:8000")

# 말풍선 아바타. 기본 아바타(주황·노랑)는 남색·회색 팔레트와 어울리지 않아 아이콘으로 바꾼다
AVATARS: dict[str, str] = {"user": ":material/person:", "assistant": ":material/support_agent:"}

# 사이드바 "자주 묻는 질문": (버튼 이름, 아이콘, 실제로 보낼 질문)
QUICK_QUESTIONS: list[tuple[str, str, str]] = [
    ("주휴수당 계산", ":material/calculate:", "주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?"),
    ("최저임금 확인", ":material/payments:", "시급 10,000원 주면 최저임금 위반인가요?"),
    ("연차 일수", ":material/event_available:", "직원 6명인 가게에서 2년 일한 직원은 연차가 며칠이에요?"),
    ("퇴직금", ":material/savings:", "주 20시간씩 1년 6개월 일한 알바도 퇴직금을 줘야 하나요?"),
    ("근로계약서 만들기", ":material/description:", "알바 근로계약서 만들어줘"),
]

# 첫 화면(대화 전)에 보여줄 기능 소개: (아이콘, 제목, 설명)
CAPABILITIES: list[tuple[str, str, str]] = [
    (":material/calculate:", "급여 계산", "주휴수당, 연장·야간·휴일 가산수당, 4대보험을 계산 도구로 정확히 계산합니다."),
    (":material/fact_check:", "최저임금 확인", "시급·월급이 올해 최저임금을 지키는지 바로 확인합니다."),
    (":material/event_available:", "연차·퇴직금 판단", "근로자 수(5인 미만 여부)와 근속 기간에 맞춰 연차 일수와 퇴직금을 판단합니다."),
    (":material/gavel:", "법 조문 근거", "근로기준법·최저임금법·퇴직급여법 원문에서 근거 조문을 찾아 함께 알려 드립니다."),
    (":material/description:", "근로계약서 작성", "표준 양식으로 계약서를 만들고 PDF·워드 파일로 내려받을 수 있습니다."),
]

st.set_page_config(page_title="사장님 세무·노무 비서", page_icon=":material/receipt_long:")
st.title("사장님 세무·노무 비서")


@st.cache_data(ttl=60)
def backend() -> str:
    try:
        return httpx.get(f"{API_URL}/health", timeout=5).json().get("llm_backend", "ollama")
    except httpx.HTTPError:
        return "unknown"


# 화면 안내는 서버의 실제 백엔드에 맞춘다 (클라우드 모드인데 "외부로 전송되지 않습니다"라고 하면 거짓말이 된다)
if backend() == "vllm":
    st.caption(":material/cloud: 클라우드 모드: 질문이 본인 Modal 계정의 GPU 서버로 전송됩니다. 실제 직원 정보는 로컬 모드에서 쓰세요.")
elif backend() == "unknown":  # API 서버가 꺼져 있으면 어느 모드인지 알 수 없다
    st.caption(":material/warning: API 서버에 연결하지 못해 동작 모드를 확인하지 못했습니다. 서버를 켠 뒤 새로고침해 주세요.")
else:
    st.caption(":material/lock: 로컬 모드: 이 컴퓨터의 LLM으로 동작하며, 입력한 내용은 외부로 전송되지 않습니다.")

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.contract_draft = {}  # 근로계약서 입력값 (서버가 돌려준 걸 다음 질문에 그대로 보낸다)

quick_prompt: str | None = None  # 사이드바에서 누른 자주 묻는 질문 (입력창에 친 것과 똑같이 보낸다)
with st.sidebar:
    # 다른 직원 계약서를 처음부터 쓰거나 대화를 정리할 때. 서버는 상태를 저장하지 않으므로 화면 값만 지우면 된다.
    if st.button("새 대화 시작", icon=":material/add_comment:", width="stretch"):
        st.session_state.messages = []
        st.session_state.contract_draft = {}
        st.rerun()

    st.markdown("**자주 묻는 질문**")
    with st.container(gap="small"):
        for label, icon, question in QUICK_QUESTIONS:
            # primary 버튼은 화면에 하나(PDF 내려받기)만 두므로 여기는 글자형(tertiary) 버튼을 쓴다
            if st.button(label, icon=icon, help=question, key=f"quick-{label}", type="tertiary"):
                quick_prompt = question

    st.divider()
    st.caption(
        "답변은 법령과 계산 도구에 근거한 참고용 안내이며 법률 자문이 아닙니다. "
        "중요한 결정은 노무사·세무사와 한 번 더 확인하세요.\n\n"
        "주민등록번호·계좌번호 같은 민감한 개인정보는 입력하지 마세요."
    )


@st.cache_data(show_spinner=False, max_entries=32, ttl=3600)  # 이름이 든 파일을 오래 들고 있지 않게 (보안 감사)
def contract_pdf(markdown: str, title: str) -> bytes:
    """화면이 다시 그려질 때마다 PDF를 새로 만들지 않도록 같은 본문은 캐시한다."""
    return to_pdf(markdown, title)


@st.cache_data(show_spinner=False, max_entries=32, ttl=3600)  # 이름이 든 파일을 오래 들고 있지 않게 (보안 감사)
def contract_docx(markdown: str, title: str) -> bytes:
    """워드 파일도 같은 본문이면 캐시한 것을 쓴다."""
    return to_docx(markdown, title)


def render_documents(documents: list[dict], msg_index: int) -> None:
    """계약서 같은 문서는 LLM 답변과 따로, 도구가 만든 그대로 보여준다."""
    for i, doc in enumerate(documents):
        with st.container(border=True):
            st.markdown(doc["markdown"])
        name = contract_filename(doc["markdown"], doc["title"])
        pdf_col, docx_col, _ = st.columns([1, 1, 1])
        # 변환이 실패해도 대화 화면 전체가 막히지 않게 버튼별로 따로 처리한다 (QA 지적)
        with pdf_col:
            try:
                st.download_button(
                    "📄 PDF로 내려받기", contract_pdf(doc["markdown"], doc["title"]), file_name=f"{name}.pdf",
                    mime="application/pdf", key=f"doc-pdf-{msg_index}-{i}", type="primary", width="stretch",
                )
            except Exception:  # noqa: BLE001 - 어떤 변환 오류든 화면은 계속 보여야 한다
                st.warning("PDF를 만들지 못했습니다. 워드 파일로 내려받아 주세요.")
        with docx_col:
            try:
                st.download_button(
                    "📝 워드로 내려받기", contract_docx(doc["markdown"], doc["title"]), file_name=f"{name}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    key=f"doc-docx-{msg_index}-{i}", width="stretch",
                )
            except Exception:  # noqa: BLE001
                st.warning("워드 파일을 만들지 못했습니다.")
        if missing := pdf_unsupported_chars(doc["markdown"]):
            st.caption(
                f"PDF 글꼴에 없는 글자({' '.join(missing[:5])})는 PDF에서 '?'로 표시됩니다. 워드 파일에는 그대로 들어갑니다."
            )


def render_empty_state() -> None:
    """대화 전 첫 화면. 무엇을 물어볼 수 있는지 업무 항목처럼 정리해 보여준다."""
    st.markdown("직원 2~5명을 둔 사장님의 노무 질문에 **계산 결과**와 **법 조문 근거**를 함께 답해 드립니다.")
    with st.container(border=True):
        st.markdown("##### 이런 일을 도와드립니다")
        for icon, title, desc in CAPABILITIES:
            st.markdown(f"{icon} **{title}**  \n{desc}")
    st.caption("아래 입력창에 질문을 쓰거나, 왼쪽 메뉴(모바일은 왼쪽 위 버튼)의 자주 묻는 질문을 눌러 시작하세요.")


def send(prompt: str) -> None:
    """질문 하나를 서버에 보내고 답을 그린다. 입력창과 자주 묻는 질문 버튼이 모두 이 함수를 거친다."""
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar=AVATARS["user"]):
        st.markdown(prompt)

    with st.chat_message("assistant", avatar=AVATARS["assistant"]), st.spinner("계산하고 법령을 찾는 중..."):
        # LLM에는 role·content만 보낸다 (문서 본문은 보내지 않음)
        # 서버는 기록 한 개당 8000자까지 받는다 (app/main.py). 경고문이 붙은 긴 답도 잘라 보내 대화가 막히지 않게 한다.
        history = [{"role": m["role"], "content": m["content"][:8000]} for m in st.session_state.messages[:-1][-6:]]
        try:
            r = httpx.post(f"{API_URL}/chat", json={"message": prompt, "history": history, "contract_draft": st.session_state.contract_draft}, timeout=180)
            try:
                res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            except ValueError:  # JSON이라면서 본문이 깨진 경우 traceback 대신 오류 안내로 처리
                res = {}
        except httpx.TimeoutException:
            res, r = {"error": "응답이 너무 오래 걸려 중단했습니다. 다시 시도해 주세요."}, None
        except httpx.HTTPError:
            res, r = {"error": "API 서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인해 주세요."}, None
        if r is not None and r.status_code != 200 and "error" not in res:
            res = {"error": f"서버 오류가 났습니다 (HTTP {r.status_code}). 다시 시도해 주세요."}
        if "error" in res or "answer" not in res:
            # 실패한 질문은 대화 기록에서 빼서, 다시 물어볼 때 LLM 기록이 꼬이지 않게 한다
            st.session_state.messages.pop()
            st.error(res.get("error", "알 수 없는 오류가 났습니다."))
            st.stop()
        st.session_state.contract_draft = res.get("contract_draft", {})
        st.markdown(res["answer"])
        documents = res.get("documents", [])
        render_documents(documents, len(st.session_state.messages))
        if res.get("tool_calls"):
            with st.expander(f"사용한 도구 {len(res['tool_calls'])}개 · {res['latency_ms']}ms", icon=":material/build:"):
                st.json(res["tool_calls"])
    st.session_state.messages.append({"role": "assistant", "content": res["answer"], "documents": documents})


# 서버는 2,000자를 넘는 질문을 받지 않는다 (app/main.py ChatRequest). 입력창에서 미리 막는다.
# chat_input은 호출 순서와 관계없이 화면 아래에 고정되므로, 빈 화면 여부를 정하려고 먼저 읽는다
prompt = st.chat_input("예: 주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?", max_chars=2000) or quick_prompt

if not st.session_state.messages and not prompt:
    render_empty_state()

# 다운로드 버튼을 누르면 화면이 다시 그려지므로, 문서도 대화 기록에 저장해 두고 매번 다시 그린다
for idx, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"], avatar=AVATARS.get(m["role"])):
        st.markdown(m["content"])
        render_documents(m.get("documents", []), idx)

if prompt:
    send(prompt)
