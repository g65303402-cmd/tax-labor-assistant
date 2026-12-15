from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # 로컬 LLM 서버 (Ollama의 OpenAI 호환 엔드포인트). vLLM으로 바꿔도 URL만 바꾸면 된다.
    llm_base_url: str = "http://localhost:11434/v1"
    # ollama(로컬, 기본) | vllm(deploy/modal_vllm.py로 띄운 Modal 서버). thinking 끄는 요청 형식이 다르다
    llm_backend: str = "ollama"
    llm_api_key: str = "local-no-key"  # vLLM 서버에 --api-key를 걸었으면 같은 값
    # Modal 프록시 인증 토큰(deploy/modal_vllm.py의 requires_proxy_auth). 있으면 Modal-Key/Modal-Secret 헤더로 보낸다.
    # 이 헤더가 없는 요청은 Modal이 컨테이너 앞에서 거부해 GPU를 깨우지 못한다 (비용 보호).
    modal_proxy_key: str = ""
    modal_proxy_secret: str = ""
    # 호출당 제한시간·재시도 (openai 기본값 600초·2회면 최악 30분 대기)
    llm_timeout_s: float = 120
    llm_max_retries: int = 1
    # ollama/Modelfile로 만든 컨텍스트 8K 버전 (기본 qwen3.5:9b는 4096이라 프롬프트 앞부분이 잘린다)
    llm_model: str = "tax-qwen3.5:9b"
    llm_temperature: float = 0.1
    # thinking 설정. "none"이면 추론 없이 바로 답하고, 빈 문자열이면 모델 기본값(켜짐)을 쓴다.
    # 도구를 고르는 첫 호출은 켜 두고(끄면 법령 질문에서 도구를 건너뜀: 도구 정확도 100% → 70%),
    # 도구 결과를 받아 답을 쓰는 호출은 끈다.
    llm_reasoning_effort: str = ""
    llm_answer_reasoning_effort: str = "none"
    # 출력 검증(app/guardrails.py): 알려진 오답이 있으면 다시 쓰게 하고, 그래도 남으면 정정 문구를 붙인다
    guardrail_enabled: bool = True
    # Langfuse에 질문·답변 본문을 남길지. false면 모든 문자열을 [가림]으로 바꾸고 숫자·구조(토큰·지연·도구 이름)만 남긴다.
    # true여도 근로자·사업장 이름, 주민번호·전화번호·이메일, 계약서 본문은 가린다 (app/observability.py mask_pii).
    langfuse_record_text: bool = True
    # 공개 데모 질문 수 상한 (app/quota.py). 0 = 제한 없음. 하루 기준은 한국 시간 자정.
    demo_daily_limit: int = 0  # 전체 방문자 합계
    demo_ip_daily_limit: int = 0  # 방문자(IP)별
    # 카운터를 둘 Modal Dict 이름. 비우면 프로세스 메모리(재시작하면 0, 로컬 전용)
    demo_quota_dict: str = ""
    # 답변 하나의 최대 생성 토큰 (0 = 서버 기본). 공개 데모에서 긴 출력으로 GPU를 오래 잡는 것을 막는다
    llm_max_tokens: int = 0

    # 임베딩 (로컬 실행, Hugging Face에서 최초 1회 다운로드)
    embed_model: str = "nlpai-lab/KURE-v1"

    # 벡터 DB: Qdrant 로컬 모드 (Docker 없이 파일로 저장)
    qdrant_path: str = str(ROOT / "storage" / "qdrant")
    collection: str = "labor_law"
    top_k: int = 5

    # 검색 방식: dense(임베딩만) | hybrid(임베딩+BM25, RRF 결합) | hybrid_rerank(hybrid 후보를 리랭커로 재정렬)
    # dense로 확정 (eval/run_retrieval_eval.py, 법령 원문 4개 + 시드 = 청크 328개, 16문항):
    #   사용자 말투 질문  hit@1  dense 88% / hybrid 75% / hybrid_rerank 75%
    #   LLM이 쓴 검색어   hit@1  dense 94% / hybrid 81% / hybrid_rerank 75%
    # "마지막 월급"↔"금품 청산"처럼 말투와 법률 용어가 달라 BM25가 엉뚱한 조문을 올린다. 리랭커는 느리고(수 초) 순위도 못 올렸다.
    search_mode: str = "dense"
    candidate_k: int = 20  # dense·BM25 각각에서 가져올 후보 수
    rrf_k: int = 60  # Reciprocal Rank Fusion 상수 (논문 기본값)
    rerank_model: str = "dragonkue/bge-reranker-v2-m3-ko"

    raw_dir: str = str(ROOT / "data" / "raw")

    # 법제처 Open API 인증키(OC). https://open.law.go.kr 에서 신청
    law_api_oc: str = ""

    # Langfuse 관측 (셀프호스팅). 키가 비어 있으면 꺼진다
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"


settings = Settings()
