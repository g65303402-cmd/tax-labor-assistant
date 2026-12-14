"""Langfuse 관측 (선택). 키가 없거나 langfuse 패키지가 없으면 모든 기능이 아무 일도 하지 않는다.

켜는 법: 셀프호스팅 Langfuse(docker compose)에서 프로젝트 키를 만들어 .env에
LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 를 넣는다 (langfuse는 uv sync가 함께 설치).
기록되는 것: 질문 1건 = trace 1개, 그 안에 LLM 호출(프롬프트·토큰·지연)과 도구 실행(인자·결과)이 span으로 들어간다.
"""
from __future__ import annotations

import logging
from functools import lru_cache

from app.config import settings

log = logging.getLogger(__name__)


@lru_cache
def enabled() -> bool:
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return False
    try:
        from langfuse import Langfuse

        # .env 값은 pydantic이 읽을 뿐 환경변수로 내보내지 않으므로 클라이언트를 직접 초기화한다
        Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        return True
    except Exception as e:  # noqa: BLE001 — 패키지 없음·버전 차이·서버 오류 등 무엇이든 관측 없이 계속 동작
        log.warning("Langfuse를 켜지 못해 관측 없이 실행합니다: %s", e)
        return False


def observe(name: str, as_type: str | None = None, capture_input: bool | None = None):
    """Langfuse가 켜져 있으면 @observe, 아니면 아무것도 하지 않는 데코레이터.

    capture_input=False면 함수 입력(대화 전체 등)을 기록하지 않는다 (개인정보 사본을 줄이기 위해).
    """

    def deco(fn):
        if not enabled():
            return fn
        from langfuse import observe as lf_observe

        options = {k: v for k, v in {"as_type": as_type, "capture_input": capture_input}.items() if v is not None}
        try:
            return lf_observe(name=name, **options)(fn)
        except TypeError:  # as_type을 모르는 SDK 버전: 입력 기록 끄기(capture_input)는 유지한다
            options.pop("as_type", None)
            try:
                return lf_observe(name=name, **options)(fn)
            except TypeError:
                return lf_observe(name=name)(fn)

    return deco


def openai_client_class():
    """Langfuse가 켜져 있으면 LLM 호출을 자동 기록하는 OpenAI 클래스, 아니면 원래 OpenAI."""
    if enabled():
        from langfuse.openai import OpenAI
    else:
        from openai import OpenAI
    return OpenAI


def flush() -> None:
    """프로그램이 끝나기 전에 남은 기록을 보낸다 (평가 스크립트, 서버 종료 시)."""
    if enabled():
        from langfuse import get_client

        get_client().flush()
