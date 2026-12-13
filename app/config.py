from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # 로컬 LLM 서버 (Ollama의 OpenAI 호환 엔드포인트). vLLM으로 바꿔도 URL만 바꾸면 된다.
    llm_base_url: str = "http://localhost:11434/v1"
    # ollama/Modelfile로 만든 컨텍스트 8K 버전 (기본 qwen3.5:9b는 4096이라 프롬프트 앞부분이 잘린다)
    llm_model: str = "tax-qwen3.5:9b"
    llm_temperature: float = 0.1
    # thinking 설정. "none"이면 추론 없이 바로 답하고, 빈 문자열이면 모델 기본값(켜짐)을 쓴다.
    # 도구를 고르는 첫 호출은 켜 두고(끄면 법령 질문에서 도구를 건너뜀: 도구 정확도 100% → 70%),
    # 도구 결과를 받아 답을 쓰는 호출은 끈다.
    llm_reasoning_effort: str = ""
    llm_answer_reasoning_effort: str = "none"

    # 임베딩 (로컬 실행, Hugging Face에서 최초 1회 다운로드)
    embed_model: str = "nlpai-lab/KURE-v1"

    # 벡터 DB: Qdrant 로컬 모드 (Docker 없이 파일로 저장)
    qdrant_path: str = str(ROOT / "storage" / "qdrant")
    collection: str = "labor_law"
    top_k: int = 5

    # 검색 방식: dense(임베딩만) | hybrid(임베딩+BM25, RRF 결합) | hybrid_rerank(hybrid 후보를 리랭커로 재정렬)
    # 2026-11-29 시드 문서(청크 15개) 평가에서는 dense가 가장 좋았다 → 법령 원문 수집 후 다시 비교할 것
    search_mode: str = "dense"
    candidate_k: int = 20  # dense·BM25 각각에서 가져올 후보 수
    rrf_k: int = 60  # Reciprocal Rank Fusion 상수 (논문 기본값)
    rerank_model: str = "dragonkue/bge-reranker-v2-m3-ko"

    raw_dir: str = str(ROOT / "data" / "raw")

    # 법제처 Open API 인증키(OC). https://open.law.go.kr 에서 신청
    law_api_oc: str = ""


settings = Settings()
