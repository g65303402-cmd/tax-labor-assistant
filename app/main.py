"""FastAPI 서버. 실행: uv run uvicorn app.main:app --reload"""
import logging
from contextlib import asynccontextmanager

import httpx
import openai
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import agent, observability
from app.config import settings
from app.tools.registry import run_tool


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    observability.flush()  # 종료 전에 Langfuse로 남은 기록을 보낸다


app = FastAPI(title="세무·노무 AI 비서", version="0.1.0", lifespan=lifespan)
log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    contract_draft: dict = {}  # 이전 응답의 contract_draft를 그대로 돌려보낸다


class ToolRequest(BaseModel):
    arguments: dict


@app.get("/health")
def health():
    """LLM 서버가 살아 있고 설정한 모델이 올라와 있는지 확인한다 (ollama: /api/tags, vllm: /v1/models)."""
    try:
        if settings.llm_backend == "vllm":
            r = httpx.get(
                f"{settings.llm_base_url}/models", headers={"Authorization": f"Bearer {settings.llm_api_key}"}, timeout=10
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
        }
    except (httpx.HTTPError, ValueError):
        return {"status": "llm_unreachable", "llm_backend": settings.llm_backend, "llm_base_url": settings.llm_base_url}


@app.post("/chat")
def chat(req: ChatRequest):
    """LLM 서버 장애는 503, 그 밖의 오류는 500으로 돌려준다. 둘 다 JSON {"error": ...}라 UI가 안내 문구를 띄울 수 있다.

    내부 예외 메시지(주소·키·경로가 들어갈 수 있음)는 응답에 넣지 않고 서버 로그에만 남긴다.
    """
    try:
        return agent.answer(req.message, req.history, req.contract_draft)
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
