"""채팅 UI. 실행: uv run streamlit run ui/streamlit_app.py"""
import os

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="사장님 세무·노무 비서", page_icon="🧾")
st.title("🧾 사장님 세무·노무 비서")


@st.cache_data(ttl=60)
def backend() -> str:
    try:
        return httpx.get(f"{API_URL}/health", timeout=5).json().get("llm_backend", "ollama")
    except httpx.HTTPError:
        return "unknown"


# 화면 안내는 서버의 실제 백엔드에 맞춘다 (클라우드 모드인데 "외부로 전송되지 않습니다"라고 하면 거짓말이 된다)
if backend() == "vllm":
    st.caption("☁️ 클라우드 모드: 질문이 본인 Modal 계정의 GPU 서버로 전송됩니다. 실제 직원 정보는 로컬 모드에서 쓰세요.")
elif backend() == "unknown":  # API 서버가 꺼져 있으면 어느 모드인지 알 수 없다
    st.caption("⚠️ API 서버에 연결하지 못해 동작 모드를 확인하지 못했습니다. 서버를 켠 뒤 새로고침해 주세요.")
else:
    st.caption("🔒 로컬 모드: 이 컴퓨터의 LLM으로 동작하며, 입력한 내용은 외부로 전송되지 않습니다.")

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.contract_draft = {}  # 근로계약서 입력값 (서버가 돌려준 걸 다음 질문에 그대로 보낸다)

with st.sidebar:
    # 다른 직원 계약서를 처음부터 쓰거나 대화를 정리할 때. 서버는 상태를 저장하지 않으므로 화면 값만 지우면 된다.
    if st.button("🆕 새 대화 시작", width="stretch"):
        st.session_state.messages = []
        st.session_state.contract_draft = {}
        st.rerun()


def render_documents(documents: list[dict], msg_index: int) -> None:
    """계약서 같은 문서는 LLM 답변과 따로, 도구가 만든 그대로 보여준다."""
    for i, doc in enumerate(documents):
        with st.container(border=True):
            st.markdown(doc["markdown"])
        st.download_button(
            f"📄 {doc['title']} 내려받기 (.md)", doc["markdown"], file_name=f"{doc['title']}.md",
            mime="text/markdown", key=f"doc-{msg_index}-{i}",
        )


# 다운로드 버튼을 누르면 화면이 다시 그려지므로, 문서도 대화 기록에 저장해 두고 매번 다시 그린다
for idx, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        render_documents(m.get("documents", []), idx)

# 서버는 2,000자를 넘는 질문을 받지 않는다 (app/main.py ChatRequest). 입력창에서 미리 막는다.
if prompt := st.chat_input("예: 주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?", max_chars=2000):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"), st.spinner("계산하고 법령을 찾는 중..."):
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
            with st.expander(f"🔧 사용한 도구 {len(res['tool_calls'])}개 · {res['latency_ms']}ms"):
                st.json(res["tool_calls"])
    st.session_state.messages.append({"role": "assistant", "content": res["answer"], "documents": documents})
