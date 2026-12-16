"""Langfuse 관측 (선택). 키가 없거나 langfuse 패키지가 없으면 모든 기능이 아무 일도 하지 않는다.

켜는 법: 셀프호스팅 Langfuse(docker compose)에서 프로젝트 키를 만들어 .env에
LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 를 넣는다 (langfuse는 uv sync가 함께 설치).
기록되는 것: 질문 1건 = trace 1개, 그 안에 LLM 호출(프롬프트·토큰·지연)과 도구 실행(인자·결과)이 span으로 들어간다.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

from app.config import settings
from app.pii import PII_PATTERNS

log = logging.getLogger(__name__)

MASK = "[가림]"
# 값을 통째로 가리는 키: 근로자·사업장 이름, 근무 장소, 계약서 본문(이름이 들어 있음)
_PII_KEYS = frozenset({"employee_name", "employer_name", "workplace", "contract_markdown", "markdown"})
# 문장 속에서 가리는 패턴: 주민등록번호, 휴대전화·일반 전화번호, 계좌번호, 이메일.
# 모든 반복에 상한을 둔다. 상한 없는 [\w.+-]+@ 패턴은 긴 입력 하나로 서버를 수십 분 멈췄다 (보안 감사 지적).
_PII_PATTERNS = PII_PATTERNS  # app/pii.py (직원 저장소와 같은 패턴)
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4}")
# 이 요청에 등록 직원 정보가 쓰였는지 (켜지면 기록의 모든 문자열을 가림). Langfuse는 span을 만들고 고칠 때
# 같은 스레드에서 mask를 부르므로 요청 처리 중에 켠 값이 그대로 보인다.
_SENSITIVE: ContextVar[bool] = ContextVar("employee_data_in_request", default=False)
MAX_MASK_TEXT = 20_000  # 이보다 긴 문자열은 검사하지 않고 통째로 가린다 (처리 시간 상한)


def _mask_text(text: str, names: frozenset[str]) -> str:
    if not settings.langfuse_record_text or len(text) > MAX_MASK_TEXT:
        return MASK
    for pattern in _PII_PATTERNS:
        text = pattern.sub(MASK, text)
    if "@" in text:
        text = _EMAIL.sub(MASK, text)
    for name in names:  # 같은 기록 안에서 이름으로 확인된 값은 문장 속에서도 가린다
        text = text.replace(name, MASK)
    return text


def _collect_names(data: object, found: set[str]) -> None:
    if isinstance(data, dict):
        for k, v in data.items():
            if k in ("employee_name", "employer_name", "workplace") and isinstance(v, str) and len(v.strip()) >= 2:
                found.add(v.strip())
            _collect_names(v, found)
    elif isinstance(data, (list, tuple)):
        for v in data:
            _collect_names(v, found)
    elif isinstance(data, str) and data.lstrip().startswith("{"):
        try:  # 도구 인자·결과는 JSON 문자열로 기록되기도 한다
            _collect_names(json.loads(data), found)
        except ValueError:
            pass


def _mask(data: object, names: frozenset[str]) -> object:
    if isinstance(data, dict):
        return {k: MASK if k in _PII_KEYS and v not in (None, "") else _mask(v, names) for k, v in data.items()}
    if isinstance(data, list):
        return [_mask(v, names) for v in data]
    if isinstance(data, tuple):
        return tuple(_mask(v, names) for v in data)
    if isinstance(data, str):
        if data.lstrip().startswith("{"):
            try:  # JSON 문자열이면 풀어서 키 단위로 가린 뒤 다시 문자열로
                return json.dumps(_mask(json.loads(data), names), ensure_ascii=False)
            except ValueError:
                pass
        return _mask_text(data, names)
    return data


def mask_pii(*, data: object, **_: object) -> object:
    """Langfuse로 보내기 전에 개인정보를 가린다 (Langfuse(mask=...)가 입력·출력·메타데이터마다 부른다).

    - 이름·근무 장소·계약서 본문 키는 값을 통째로 가리고, 같은 기록 안의 문장에서도 그 이름을 가린다.
    - 주민등록번호·전화번호·이메일 패턴을 가린다.
    - LANGFUSE_RECORD_TEXT=false면 모든 문자열을 가리고 숫자·구조만 남긴다.
    한계: 이름 키 없이 문장에만 나온 이름(예: "홍길동 계약서 만들어줘"의 첫 질문, 첫 LLM 호출 입력)은
    같은 기록 안에서 이름으로 확인되지 않아 남는다. 실제 직원 정보를 다룰 때는 LANGFUSE_RECORD_TEXT=false를 쓴다.
    """
    try:
        if _SENSITIVE.get():
            return _mask_all(data)
        names: set[str] = set()
        _collect_names(data, names)
        return _mask(data, frozenset(names))
    except Exception:  # noqa: BLE001 — 가리기에 실패하면 원문을 보내지 않고 통째로 가린다
        return MASK


def _mask_all(data: object) -> object:
    """모든 문자열을 가리고 구조만 남긴다. 숫자도 금액일 수 있어 함께 가린다 (bool·None은 남김)."""
    if isinstance(data, dict):
        return {k: _mask_all(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [_mask_all(v) for v in data]
    if isinstance(data, bool) or data is None:
        return data
    return MASK


@contextmanager
def sensitive_request() -> Iterator[None]:
    """이 블록 안에서 만들어지는 관측 기록은 문자열·숫자를 모두 가린다 (직원 정보를 쓴 AI 상담 요청)."""
    token = _SENSITIVE.set(True)
    try:
        yield
    finally:
        _SENSITIVE.reset(token)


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
            mask=mask_pii,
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
