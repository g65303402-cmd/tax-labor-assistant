"""LLM 클라이언트 (OpenAI 호환 API).

- ollama(기본): base_url이 localhost라 요청이 컴퓨터 밖으로 나가지 않는다.
- vllm: deploy/modal_vllm.py로 띄운 Modal 서버. 질문이 본인 Modal 계정의 클라우드 GPU로 간다.
openai 패키지는 클라이언트 라이브러리로만 쓴다. Langfuse가 켜져 있으면 호출이 자동 기록된다.
"""
from functools import lru_cache

from app.config import settings
from app.observability import openai_client_class

BACKENDS = ("ollama", "vllm")


def proxy_headers() -> dict[str, str]:
    """Modal 프록시 인증 헤더. 토큰이 설정돼 있을 때만 보낸다 (LLM 호출과 /health가 함께 쓴다)."""
    if settings.modal_proxy_key and settings.modal_proxy_secret:
        return {"Modal-Key": settings.modal_proxy_key, "Modal-Secret": settings.modal_proxy_secret}
    return {}


@lru_cache
def get_client():
    if settings.llm_backend not in BACKENDS:
        raise ValueError(f"llm_backend는 {BACKENDS} 중 하나여야 합니다: {settings.llm_backend}")
    headers = proxy_headers()
    return openai_client_class()(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        timeout=settings.llm_timeout_s,
        max_retries=settings.llm_max_retries,
        default_headers=headers or None,
    )


def thinking_kwargs(effort: str) -> dict:
    """thinking 설정을 백엔드별 요청 형식으로 바꾼다. effort: ""(모델 기본, 켜짐) | "none"(끔)."""
    if settings.llm_backend == "vllm":
        # vLLM + Qwen3.5: 요청마다 chat template 인자로 켜고 끈다 (reasoning_effort는 쓰지 않음)
        return {"extra_body": {"chat_template_kwargs": {"enable_thinking": effort != "none"}}}
    return {"reasoning_effort": effort} if effort else {}


def chat(messages: list, tools: list | None = None, reasoning_effort: str | None = None):
    """reasoning_effort를 주지 않으면 settings.llm_reasoning_effort를 쓴다."""
    kwargs = {"model": settings.llm_model, "messages": messages, "temperature": settings.llm_temperature}
    effort = settings.llm_reasoning_effort if reasoning_effort is None else reasoning_effort
    kwargs.update(thinking_kwargs(effort))
    if tools:
        kwargs["tools"] = tools
    if settings.llm_max_tokens > 0:
        kwargs["max_tokens"] = settings.llm_max_tokens
    return get_client().chat.completions.create(**kwargs)
