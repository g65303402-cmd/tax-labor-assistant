"""FastAPI 서버. 실행: uv run uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from pydantic import BaseModel

from app import agent, observability
from app.config import settings
from app.tools.registry import run_tool


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    observability.flush()  # 종료 전에 Langfuse로 남은 기록을 보낸다


app = FastAPI(title="세무·노무 AI 비서", version="0.1.0", lifespan=lifespan)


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
    return agent.answer(req.message, req.history, req.contract_draft)


@app.post("/tools/{name}")
def call_tool(name: str, req: ToolRequest):
    """LLM 없이 계산 도구만 직접 호출 (디버깅·프론트 계산기용)."""
    return run_tool(name, req.arguments)
