"""채팅 UI. 실행: uv run streamlit run ui/streamlit_app.py

디자인 방향은 "모던 장부"다. 색·글꼴은 .streamlit/config.toml의 [theme], 테마로 안 되는 부분은 ui/style.css에서 정한다.
"""
import os
import sys
from pathlib import Path

import httpx
import streamlit as st

# streamlit은 ui/ 폴더만 불러오기 경로에 넣으므로, 계약서 PDF·워드 변환(app/documents.py)을 쓰려고 프로젝트 루트를 추가한다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.documents import contract_filename, pdf_unsupported_chars, to_docx, to_pdf
from ui.view_helpers import (
    client_from_headers,
    error_text,
    legal_sources,
    limit_notice,
    limit_reached,
    result_cards,
    session_limit,
    spinner_text,
)

API_URL = os.getenv("API_URL", "http://localhost:8000")
# 공개 데모에서 한 세션이 물어볼 수 있는 질문 수 (0 또는 미설정: 무제한)
SESSION_LIMIT = session_limit(os.getenv("DEMO_SESSION_LIMIT"))
STYLE_PATH = Path(__file__).resolve().parent / "style.css"

# 말풍선 아바타. 기본 아바타(주황·노랑)는 팔레트와 어울리지 않아 아이콘으로 바꾼다
AVATARS: dict[str, str] = {"user": ":material/person:", "assistant": ":material/support_agent:"}

# 자주 묻는 질문: (버튼 이름, 아이콘, 실제로 보낼 질문). 사이드바와 첫 화면 칩이 함께 쓴다
QUICK_QUESTIONS: list[tuple[str, str, str]] = [
    ("주휴수당 계산", ":material/calculate:", "주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?"),
    ("최저임금 확인", ":material/payments:", "시급 10,000원 주면 최저임금 위반인가요?"),
    ("연차 일수", ":material/event_available:", "직원 6명인 가게에서 2년 일한 직원은 연차가 며칠이에요?"),
    ("퇴직금", ":material/savings:", "주 20시간씩 1년 6개월 일한 알바도 퇴직금을 줘야 하나요?"),
    ("근로계약서 만들기", ":material/description:", "알바 근로계약서 만들어줘"),
]

# 첫 화면(대화 전)에 보여줄 기능 소개: (아이콘, 제목, 설명). 모바일에서는 설명을 숨겨 입력창이 한 화면에 들어오게 한다
CAPABILITIES: list[tuple[str, str, str]] = [
    (":material/calculate:", "급여 계산", "주휴수당, 연장·야간·휴일 가산수당, 4대보험을 계산 도구로 정확히 계산합니다."),
    (":material/fact_check:", "최저임금 확인", "시급·월급이 올해 최저임금을 지키는지 바로 확인합니다."),
    (":material/event_available:", "연차·퇴직금 판단", "근로자 수(5인 미만 여부)와 근속 기간에 맞춰 연차 일수와 퇴직금을 판단합니다."),
    (":material/gavel:", "법 조문 근거", "근로기준법·최저임금법·퇴직급여법 원문에서 근거 조문을 찾아 함께 알려 드립니다."),
    (":material/description:", "근로계약서 작성", "표준 양식으로 계약서를 만들고 PDF·워드 파일로 내려받을 수 있습니다."),
]

st.set_page_config(page_title="사장님 세무·노무 비서", page_icon=":material/receipt_long:")
# 테마로 표현할 수 없는 카드·칩·모바일 배치는 style.css 한 곳에서만 불러온다 (data-testid·st-key 선택자만 사용)
st.html(f"<style>{STYLE_PATH.read_text(encoding='utf-8')}</style>")


@st.cache_data(ttl=60)
def backend() -> str:
    """서버의 LLM 백엔드(ollama·vllm). deep=false라 클라우드 GPU를 깨우지 않고 설정값만 받아 온다."""
    try:
        return httpx.get(f"{API_URL}/health", params={"deep": "false"}, timeout=5).json().get("llm_backend", "ollama")
    except (httpx.HTTPError, ValueError):
        return "unknown"


if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.contract_draft = {}  # 근로계약서 입력값 (서버가 돌려준 걸 다음 질문에 그대로 보낸다)
# 데모 질문 한도용 카운터. "새 대화 시작"으로 지워지지 않도록 대화 기록과 따로 둔다
st.session_state.setdefault("asked", 0)
limited = limit_reached(st.session_state.asked, SESSION_LIMIT)


def queue_question(question: str) -> None:
    """자주 묻는 질문 버튼 콜백. 다음 실행에서 한 번만 꺼내 쓰므로 같은 질문이 두 번 가지 않는다."""
    st.session_state.queued_question = question


st.badge("AI 노무 장부", icon=":material/receipt_long:", color="green")
st.title("사장님 세무·노무 비서")

# 화면 안내는 서버의 실제 백엔드에 맞춘다 (클라우드 모드인데 "외부로 전송되지 않습니다"라고 하면 거짓말이 된다)
if backend() == "vllm":
    st.caption(":material/cloud: 공개 데모: 질문이 클라우드 GPU 데모 서버로 전송됩니다. 실제 직원 이름·주민번호 등 개인정보는 넣지 마세요.")
elif backend() == "unknown":  # API 서버가 꺼져 있으면 어느 모드인지 알 수 없다
    st.caption(":material/warning: API 서버에 연결하지 못해 동작 모드를 확인하지 못했습니다. 서버를 켠 뒤 새로고침해 주세요.")
else:
    st.caption(":material/lock: 로컬 모드: 이 컴퓨터의 LLM으로 동작하며, 입력한 내용은 외부로 전송되지 않습니다.")

with st.sidebar:
    # 다른 직원 계약서를 처음부터 쓰거나 대화를 정리할 때. 서버는 상태를 저장하지 않으므로 화면 값만 지우면 된다.
    # 데모 질문 수(asked)는 일부러 지우지 않는다.
    if st.button("새 대화 시작", icon=":material/add_comment:", width="stretch"):
        st.session_state.messages = []
        st.session_state.contract_draft = {}
        st.session_state.pop("queued_question", None)
        st.rerun()

    st.markdown("**자주 묻는 질문**")
    with st.container(gap="small", key="sidebar-quick"):
        for label, icon, question in QUICK_QUESTIONS:
            # primary 버튼은 화면에 하나(PDF 내려받기)만 두므로 여기는 글자형(tertiary) 버튼을 쓴다
            st.button(
                label, icon=icon, help=question, key=f"quick-{label}", type="tertiary",
                on_click=queue_question, args=(question,), disabled=limited,
            )

    if SESSION_LIMIT:
        st.caption(f"데모 질문 {min(st.session_state.asked, SESSION_LIMIT)} / {SESSION_LIMIT}개 사용")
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


def render_result_cards(tool_calls: list[dict] | None, msg_index: int) -> None:
    """계산 도구가 낸 금액을 답변 맨 위에 큰 카드로 보여준다. 위반·대상 아님은 다른 색 카드로 구분한다."""
    for i, card in enumerate(result_cards(tool_calls)):
        tone = "ok" if card.ok else "warn"
        with st.container(key=f"result-{tone}-{msg_index}-{i}"):
            cols = st.columns(len(card.metrics))
            for col, (label, value) in zip(cols, card.metrics, strict=True):
                col.metric(label, value)
            if card.caption:
                st.caption(card.caption)


def render_sources(tool_calls: list[dict] | None) -> None:
    """근거 조문은 답변을 가리지 않게 접어 둔다."""
    sources = legal_sources(tool_calls)
    if not sources:
        return
    with st.expander(f"근거 법 조문 {len(sources)}건", icon=":material/gavel:"):
        for s in sources:
            st.markdown(f"**{s.title}**")
            if s.text:
                st.caption(s.text)


def render_assistant(m: dict, msg_index: int) -> None:
    """답변 한 개: 금액 카드 → 답변 본문 → 계약서 → 근거 조문(접힘) → 도구 기록(접힘)."""
    tool_calls = m.get("tool_calls") or []
    render_result_cards(tool_calls, msg_index)
    st.markdown(m["content"])
    render_documents(m.get("documents", []), msg_index)
    render_sources(tool_calls)
    if tool_calls:
        label = f"계산 과정 보기 · 도구 {len(tool_calls)}개"
        if m.get("latency_ms") is not None:
            label += f" · {m['latency_ms'] / 1000:.1f}초"
        with st.expander(label, icon=":material/build:"):
            st.json(tool_calls, expanded=1)


def render_empty_state() -> None:
    """대화 전 첫 화면. 모바일에서도 입력창과 바로 물어보기 칩이 스크롤 없이 보이도록 짧게 구성한다."""
    st.markdown("직원 2~5명을 둔 사장님의 노무 질문에 **계산 결과**와 **법 조문 근거**를 함께 답해 드립니다.")
    st.markdown("**바로 물어보기**")
    with st.container(horizontal=True, gap="small", key="quick-chips"):
        for label, icon, question in QUICK_QUESTIONS:
            st.button(
                label, icon=icon, help=question, key=f"chip-{label}",
                on_click=queue_question, args=(question,), disabled=limited,
            )
    with st.container(key="capabilities"):
        st.markdown("##### 이런 일을 도와드립니다")
        for icon, title, desc in CAPABILITIES:
            st.markdown(f"{icon} **{title}** <span class='cap-desc'>{desc}</span>", unsafe_allow_html=True)


def send(prompt: str) -> None:
    """질문 하나를 서버에 보내고 답을 그린다. 입력창과 자주 묻는 질문 버튼이 모두 이 함수를 거친다."""
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar=AVATARS["user"]):
        st.markdown(prompt)

    mode = backend()
    with st.chat_message("assistant", avatar=AVATARS["assistant"]):
        with st.spinner(spinner_text(mode)):
            # LLM에는 role·content만 보낸다 (문서 본문은 보내지 않음)
            # 서버는 기록 한 개당 8000자까지 받는다 (app/main.py). 경고문이 붙은 긴 답도 잘라 보내 대화가 막히지 않게 한다.
            history = [{"role": m["role"], "content": m["content"][:8000]} for m in st.session_state.messages[:-1][-6:]]
            try:
                client = client_from_headers(st.context.headers)  # 공개 데모: 서버가 방문자(IP)별 하루 한도를 센다
                r = httpx.post(
                    f"{API_URL}/chat",
                    json={"message": prompt, "history": history, "contract_draft": st.session_state.contract_draft},
                    headers={"X-Demo-Client": client} if client else None,
                    timeout=180,
                )
                try:
                    res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                except ValueError:  # JSON이라면서 본문이 깨진 경우 traceback 대신 오류 안내로 처리
                    res = {}
            except httpx.TimeoutException:
                res, r = {"error": error_text("timeout", mode)}, None
            except httpx.HTTPError:
                res, r = {"error": error_text("connect", mode)}, None
        soft = False  # 오류가 아니라 사용량 한도라면 빨간 오류 대신 주의 안내로 보여준다
        if r is not None and r.status_code == 429:
            res, soft = {"error": res.get("error") or "오늘 데모 사용량이 모두 찼습니다. 내일 다시 이용해 주세요."}, True
        elif r is not None and r.status_code == 503:
            res = {"error": error_text("unavailable", mode)}
        elif r is not None and r.status_code != 200 and "error" not in res:
            res = {"error": f"서버 오류가 났습니다 (HTTP {r.status_code}). 다시 시도해 주세요."}
        if "error" in res or "answer" not in res:
            # 실패한 질문은 대화 기록에서 빼서, 다시 물어볼 때 LLM 기록이 꼬이지 않게 한다
            st.session_state.messages.pop()
            message = res.get("error", "알 수 없는 오류가 났습니다.")
            if soft:
                st.warning(message, icon=":material/hourglass_top:")
            else:
                st.error(message)
            st.stop()
        st.session_state.contract_draft = res.get("contract_draft", {})
        answer = {
            "role": "assistant", "content": res["answer"], "documents": res.get("documents", []),
            "tool_calls": res.get("tool_calls", []), "latency_ms": res.get("latency_ms"),
        }
        render_assistant(answer, len(st.session_state.messages))
    st.session_state.messages.append(answer)
    st.session_state.asked += 1  # 답을 받은 질문만 센다 (서버 오류로 실패한 질문은 한도에서 빼지 않는다)
    if limit_reached(st.session_state.asked, SESSION_LIMIT):
        st.rerun()  # 마지막 질문이었다면 입력창·버튼을 바로 잠근다


# 서버는 2,000자를 넘는 질문을 받지 않는다 (app/main.py ChatRequest). 입력창에서 미리 막는다.
# chat_input은 호출 순서와 관계없이 화면 아래에 고정되므로, 빈 화면 여부를 정하려고 먼저 읽는다
typed = st.chat_input(
    "질문 한도에 도달했습니다" if limited else "예: 주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?",
    max_chars=2000, disabled=limited,
)
queued = st.session_state.pop("queued_question", None)  # 버튼으로 고른 질문은 꺼내면서 지워 한 번만 보낸다
prompt = None if limited else (typed or queued)

if not st.session_state.messages and not prompt:
    render_empty_state()

# 다운로드 버튼을 누르면 화면이 다시 그려지므로, 문서도 대화 기록에 저장해 두고 매번 다시 그린다
for idx, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"], avatar=AVATARS.get(m["role"])):
        if m["role"] == "assistant":
            render_assistant(m, idx)
        else:
            st.markdown(m["content"])

if limited:
    st.info(limit_notice(SESSION_LIMIT), icon=":material/info:")

if prompt:
    send(prompt)
