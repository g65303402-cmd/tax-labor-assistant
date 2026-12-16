"""AI 상담 페이지 (기존 채팅 화면을 그대로 옮김). 동작·문구·데모 질문 한도는 바꾸지 않는다.

계약서 문서 렌더링은 ui/components.py 공용 함수를 쓴다 (계약서함과 함께 사용).
"""
import os

import httpx
import streamlit as st

from ui import session
from ui.components import render_documents
from ui.erp_helpers import context_badge, context_note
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

# 채팅은 기존처럼 가운데 좁은 폭으로 (ERP 페이지는 넓은 폭)
st.set_page_config(layout="centered")

API_URL = os.getenv("API_URL", "http://localhost:8000")
# 공개 데모에서 한 세션이 물어볼 수 있는 질문 수 (0 또는 미설정: 무제한)
SESSION_LIMIT = session_limit(os.getenv("DEMO_SESSION_LIMIT"))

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

@st.cache_data(ttl=60)
def backend() -> str:
    """서버의 LLM 백엔드(ollama·vllm). deep=false라 클라우드 GPU를 깨우지 않고 설정값만 받아 온다."""
    try:
        return httpx.get(f"{API_URL}/health", params={"deep": "false"}, timeout=5).json().get("llm_backend", "ollama")
    except (httpx.HTTPError, ValueError):
        return "unknown"


def employee_context_allowed() -> bool:
    """서버가 등록 직원 정보 연결을 허용하는지 (/health의 employee_context. 데모·클라우드·연결 실패면 False)."""
    data = session.health()
    return bool(data and data.get("employee_context") is True)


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
st.title("AI 상담")
st.caption("사장님 세무·노무 비서: 계산·법 조문 근거와 함께 답합니다.")

# 화면 안내는 서버의 실제 백엔드에 맞춘다 (클라우드 모드인데 "외부로 전송되지 않습니다"라고 하면 거짓말이 된다)
if backend() == "vllm":
    st.caption(":material/cloud: 공개 데모: 질문이 클라우드 GPU 데모 서버로 전송됩니다. 실제 직원 이름·주민번호 등 개인정보는 넣지 마세요. 등록된 직원 정보는 AI에 전달하지 않습니다.")
elif session.is_demo():  # 데모인데 백엔드가 vllm이 아니어도 "외부로 전송되지 않습니다"라고 하면 사실과 다르다
    st.caption(":material/public: 공개 데모: 질문이 데모 서버로 전송됩니다. 실제 직원 이름·주민번호 등 개인정보는 넣지 마세요.")
elif backend() == "unknown":  # API 서버가 꺼져 있으면 어느 모드인지 알 수 없다
    st.caption(":material/warning: API 서버에 연결하지 못해 동작 모드를 확인하지 못했습니다. 서버를 켠 뒤 새로고침해 주세요.")
else:
    st.caption(":material/lock: 로컬 모드: 이 컴퓨터의 LLM으로 동작하며, 입력한 내용은 외부로 전송되지 않습니다.")

# 등록 직원 정보 연결 토글: 서버가 허용할 때(로컬 Ollama·데모 아님)만 보인다. 기본 켬 (명세 결정 3번)
use_employee_data = False
context_allowed = employee_context_allowed()
if context_allowed:
    st.session_state.setdefault("use_employee_data", True)
    use_employee_data = st.toggle(
        "등록 직원 정보 사용", key="use_employee_data",
        help="질문에 등록 직원 이름이 있으면 그 직원의 월급·가족 수 등을 계산에 씁니다. "
             "이 컴퓨터 안에서만 쓰고, 사용한 항목은 답변 위에 표시합니다.",
    )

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


def render_context(used: dict | None) -> None:
    """등록 직원 정보를 쓴 답변 위에 사용한 항목 배지(값 없음)와 안내(예: 같은 이름 여러 명)를 작게 보인다."""
    if badge := context_badge(used):
        st.badge(badge, icon=":material/badge:", color="gray")
    if note := context_note(used):
        st.caption(f":material/info: {note}")


def render_assistant(m: dict, msg_index: int) -> None:
    """답변 한 개: 금액 카드 → 답변 본문 → 계약서 → 근거 조문(접힘) → 도구 기록(접힘)."""
    tool_calls = m.get("tool_calls") or []
    render_context(m.get("employee_context_used"))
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
                body = {"message": prompt, "history": history, "contract_draft": st.session_state.contract_draft}
                if context_allowed:  # 서버가 허용할 때만 토글 값을 보낸다 (데모·클라우드에서는 보내지 않음 → 서버 기본 false)
                    body["use_employee_data"] = bool(use_employee_data)
                r = httpx.post(
                    f"{API_URL}/chat",
                    json=body,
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
            "employee_context_used": res.get("employee_context_used"),  # 다시 그려도 배지가 남게 메시지에 저장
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
