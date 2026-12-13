import pytest

from app import llm, observability
from app.config import settings


@pytest.fixture
def backend(monkeypatch):
    def set_backend(name):
        monkeypatch.setattr(settings, "llm_backend", name)

    return set_backend


def test_ollama_uses_reasoning_effort(backend):
    backend("ollama")
    assert llm.thinking_kwargs("none") == {"reasoning_effort": "none"}
    assert llm.thinking_kwargs("") == {}  # 모델 기본(thinking 켜짐)


def test_vllm_uses_chat_template_kwargs(backend):
    backend("vllm")
    assert llm.thinking_kwargs("none") == {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    assert llm.thinking_kwargs("") == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}


def test_observability_is_noop_without_keys(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_public_key", "")
    observability.enabled.cache_clear()
    try:
        def fn(x):
            return x + 1

        assert observability.observe(name="t")(fn) is fn  # 키가 없으면 함수를 그대로 돌려준다
        assert observability.openai_client_class().__module__.startswith("openai")
        observability.flush()  # 아무 일도 하지 않고 오류도 없어야 한다
    finally:
        observability.enabled.cache_clear()
