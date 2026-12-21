"""FastAPI 서버. 실행: uv run uvicorn app.main:app --reload"""
import logging
import re
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

import httpx
import openai
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from app import agent, api_erp, employee_context, observability, quota
from app.config import settings
from app.llm import proxy_headers
from app.tools.registry import run_tool


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    observability.flush()  # 종료 전에 Langfuse로 남은 기록을 보낸다


app = FastAPI(title="세무·노무 AI 비서", version="0.1.0", lifespan=lifespan)
api_erp.install(app)  # 직원·급여·계약서 API, 422 입력값 숨김, 로컬 Host 검사
log = logging.getLogger(__name__)


# 채팅 템플릿 특수 토큰(<|im_start|> 등)을 글자로 넣어 가짜 system 턴을 만드는 것을 막는다 (보안 감사 지적)
_SPECIAL_TOKEN = re.compile(r"<\|[^|<>]{1,40}\|>")


def _strip_special_tokens(text: str) -> str:
    return _SPECIAL_TOKEN.sub("", text)


class HistoryItem(BaseModel):
    # system·tool 역할을 끼워 넣어 시스템 프롬프트를 덮어쓰지 못하게 user·assistant만 받는다 (보안 감사 지적)
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)

    @field_validator("content")
    @classmethod
    def _clean(cls, v: str) -> str:
        return _strip_special_tokens(v)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[HistoryItem] = Field(default=[], max_length=20)  # UI는 최근 6개만 보낸다
    contract_draft: dict = Field(default={}, max_length=30)  # 이전 응답의 contract_draft를 그대로 돌려보낸다
    use_employee_data: bool = False  # 로컬 AI 상담 토글. 서버가 허용 조건(데모·vllm 아님)을 다시 확인한다

    @field_validator("message")
    @classmethod
    def _clean_message(cls, v: str) -> str:
        return _strip_special_tokens(v)

    @field_validator("contract_draft")
    @classmethod
    def _small_draft(cls, v: dict) -> dict:
        """계약서 입력값은 짧은 글자·숫자·요일 목록뿐이다. 큰 값은 받지 않는다 (마스킹·도구 처리 시간 보호)."""
        for key, value in v.items():
            if isinstance(value, str) and len(value) > 500:
                raise ValueError(f"contract_draft.{key}가 너무 깁니다.")
            if isinstance(value, list) and (len(value) > 7 or any(not isinstance(x, str) or len(x) > 10 for x in value)):
                raise ValueError(f"contract_draft.{key} 목록이 올바르지 않습니다.")
            if isinstance(value, dict):
                # pydantic은 ValueError만 422로 바꾼다 (TypeError는 500이 된다)
                raise ValueError(f"contract_draft.{key}에 중첩 객체는 넣을 수 없습니다.")  # noqa: TRY004
        return v


class ToolRequest(BaseModel):
    arguments: dict


@app.get("/health")
def health(deep: bool = True):
    """LLM 서버가 살아 있고 설정한 모델이 올라와 있는지 확인한다 (ollama: /api/tags, vllm: /v1/models).

    deep=false면 LLM 서버에 묻지 않고 설정만 돌려준다. 공개 데모에서 페이지를 열기만 해도
    클라우드 GPU가 깨어나 과금되는 것을 막는다.
    """
    flags = {
        "demo_mode": settings.demo_mode,
        "demo_session_ttl_s": settings.demo_session_ttl_s,
        # AI 상담에 직원 정보를 쓸 수 있는 서버인지: 공개 데모·클라우드(vllm)에서는 절대 쓰지 않는다
        "employee_context": employee_context_allowed(),
    }
    if not deep:
        return {"status": "ok", "llm_backend": settings.llm_backend, "llm_model": settings.llm_model, **flags}
    try:
        if settings.llm_backend == "vllm":
            r = httpx.get(
                f"{settings.llm_base_url}/models",
                headers={"Authorization": f"Bearer {settings.llm_api_key}", **proxy_headers()},  # 프록시 인증 없으면 Modal이 거부
                timeout=10,
            )
            models = [m["id"] for m in r.json().get("data", [])]
        else:
            root = settings.llm_base_url.removesuffix("/v1")
            models = [m["name"] for m in httpx.get(f"{root}/api/tags", timeout=3).json().get("models", [])]
        return {
            "status": "ok",
            "llm_backend": settings.llm_backend,
            "llm_model": settings.llm_model,
            "model_loaded": settings.llm_model in models,
            "observability": observability.enabled(),
            **flags,
        }
    except (httpx.HTTPError, ValueError):
        return {"status": "llm_unreachable", "llm_backend": settings.llm_backend, "llm_base_url": settings.llm_base_url, **flags}


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def employee_context_allowed() -> bool:
    """AI 상담에 등록 직원 정보를 써도 되는 서버인가.

    공개 데모·클라우드(vllm)가 아니고, LLM 주소가 이 컴퓨터(루프백)일 때만 허용한다.
    원격 Ollama 등으로 주소를 바꾸면 직원 월급이 밖으로 나가므로 막는다.
    """
    host = (urlsplit(settings.llm_base_url).hostname or "").lower()
    return not settings.demo_mode and settings.llm_backend != "vllm" and host in _LOOPBACK_HOSTS


def _employee_context(req: ChatRequest):
    """(도구 인자 채우기 함수 또는 None, 사용 기록) 또는 None(쓰지 않음).

    공개 데모·클라우드(vllm)에서는 요청이 켜 달라고 해도 직원 정보를 읽지 않는다 (조용히 미사용).
    """
    if not employee_context_allowed():
        return None
    from app.store import get_store

    store = get_store()
    match = employee_context.find_employee(req.message, store.list_employees())
    if match.employee is None:
        return (None, employee_context.Usage(employee_id=None, note=match.note)) if match.note else None
    employee, business = match.employee, store.get_business()
    usage = employee_context.Usage(employee_id=employee["id"])

    def tool_defaults(name: str, args: dict) -> tuple[dict, list[str]]:
        merged, filled = employee_context.fill(name, args, employee, business)
        usage.fields.extend(employee_context.used_fields(name, merged, employee, business))
        return merged, filled

    usage.profile = employee_context.profile_text(employee, business)
    log.info("AI 상담 직원 정보 사용 employee_id=%s", employee["id"])
    return tool_defaults, usage


@app.post("/chat")
def chat(req: ChatRequest, x_demo_client: str | None = Header(default=None, max_length=100)):
    """LLM 서버 장애는 503, 그 밖의 오류는 500으로 돌려준다. 둘 다 JSON {"error": ...}라 UI가 안내 문구를 띄울 수 있다.

    내부 예외 메시지(주소·키·경로가 들어갈 수 있음)는 응답에 넣지 않고 서버 로그에만 남긴다.
    """
    # 공개 데모 질문 수 한도. X-Demo-Client는 UI가 프록시 헤더에서 읽은 방문자 IP (API는 컨테이너 밖에 열려 있지 않다)
    if (blocked := quota.take(x_demo_client)) is not None:
        return JSONResponse(status_code=429, content={"error": blocked})
    try:
        history = [h.model_dump() for h in req.history]
        if not (req.use_employee_data and employee_context_allowed()):
            return {**agent.answer(req.message, history, req.contract_draft), "employee_context_used": None}
        # 토글이 켜진 대화는 이름이 없는 후속 질문이라도 history에 직원 월급이 실려 있을 수 있다.
        # 그래서 직원을 찾았는지와 상관없이 이 요청의 Langfuse 기록은 문자열·숫자를 모두 가린다
        with observability.sensitive_request():
            context = _employee_context(req)
            tool_defaults, usage = context if context is not None else (None, None)
            result = agent.answer(req.message, history, req.contract_draft, tool_defaults=tool_defaults,
                                  employee_profile=usage.profile if usage else None)
        return {**result, "employee_context_used": usage.as_dict() if usage else None}
    except openai.APIError:  # 연결 실패·시간 초과·LLM 서버 오류 응답
        log.exception("LLM 호출 실패")
        return JSONResponse(
            status_code=503,
            content={"error": "AI 모델 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요. (Ollama가 켜져 있는지 확인)"},
        )
    except Exception:
        log.exception("/chat 처리 실패")
        return JSONResponse(status_code=500, content={"error": "질문을 처리하다 오류가 났습니다. 다시 시도해 주세요."})


@app.post("/tools/{name}")
def call_tool(name: str, req: ToolRequest):
    """LLM 없이 계산 도구만 직접 호출 (디버깅·프론트 계산기용)."""
    return run_tool(name, req.arguments)
