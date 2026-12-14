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
else:
    st.caption("🔒 로컬 모드: 이 컴퓨터의 LLM으로 동작하며, 입력한 내용은 외부로 전송되지 않습니다.")

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.contract_draft = {}  # 근로계약서 입력값 (서버가 돌려준 걸 다음 질문에 그대로 보낸다)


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

if prompt := st.chat_input("예: 주 20시간 일하는 알바 시급 10,320원이면 주휴수당 얼마예요?"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"), st.spinner("계산하고 법령을 찾는 중..."):
        # LLM에는 role·content만 보낸다 (문서 본문은 보내지 않음)
        history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages[:-1][-6:]]
        res = httpx.post(f"{API_URL}/chat", json={"message": prompt, "history": history, "contract_draft": st.session_state.contract_draft}, timeout=180).json()
        st.session_state.contract_draft = res.get("contract_draft", {})
        st.markdown(res["answer"])
        documents = res.get("documents", [])
        render_documents(documents, len(st.session_state.messages))
        if res.get("tool_calls"):
            with st.expander(f"🔧 사용한 도구 {len(res['tool_calls'])}개 · {res['latency_ms']}ms"):
                st.json(res["tool_calls"])
    st.session_state.messages.append({"role": "assistant", "content": res["answer"], "documents": documents})
