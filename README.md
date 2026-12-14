# 🧾 사장님 세무·노무 AI 비서

직원 2~5명을 둔 소상공인을 위한 **로컬 LLM 기반** 세무·노무 상담 에이전트.
"주휴수당 얼마야?", "4명인데 연차 줘야 돼?" 같은 질문에 **정확한 계산**과 **법적 근거(조문)**를 함께 답한다.

- 🔒 **로컬 모드(기본)**: LLM·임베딩·관측(Langfuse)까지 모두 이 컴퓨터에서 실행. 급여·인사 데이터가 밖으로 나가지 않음
- ☁️ **클라우드 모드(선택)**: 설정만 바꾸면 본인 Modal 계정의 GPU(vLLM)로 추론. 질문이 Modal로 가므로 실제 직원 데이터는 로컬 모드로 쓸 것
- 🧮 **계산은 코드로**: LLM은 도구를 고르고 설명만, 금액은 검증된 함수가 계산 (단위 테스트로 보장)
- 📚 **조문 인용 RAG**: 근로기준법·최저임금법·퇴직급여법을 조문 단위로 검색

## 아키텍처

```
사용자 ─▶ Streamlit UI ─▶ FastAPI /chat ─▶ Agent 루프 (최대 5스텝)
                                            │
                       ┌────────────────────┼──────────────────────┐
                       ▼                    ▼                      ▼
              로컬 LLM (Ollama)     계산 도구 (payroll.py)    search_law (RAG)
              qwen3.5:9b 등         주휴·최저임금·4대보험·가산수당   KURE-v1 임베딩 + Qdrant
```

## 기술 스택

| 역할 | 선택 | 이유 |
|---|---|---|
| LLM | Ollama + Qwen 3.5 9B (Q4) | M-시리즈 Mac 24GB에서 임베딩과 동시 구동, 도구 호출 지원 |
| 임베딩 | nlpai-lab/KURE-v1 | BGE-M3 기반 한국어 검색 특화, MIT 라이선스 |
| 벡터 DB | Qdrant (로컬 모드) | Docker 없이 시작, 이후 서버 모드로 코드 변경 없이 전환 |
| API / UI | FastAPI / Streamlit | |
| 배포 (선택) | vLLM on Modal, L40S (`deploy/modal_vllm.py`) | 쓸 때만 과금, 5분 유휴 시 종료, API 키 필수 |
| 관측 | Langfuse 셀프호스팅 (`deploy/langfuse/`) | 질문별 LLM 호출·도구 실행·지연을 로컬에 기록 |

## 시작하기 (macOS)

```bash
# 1. 도구 설치 (최초 1회)
curl -LsSf https://astral.sh/uv/install.sh | sh     # Python 패키지 관리자
# Ollama: https://ollama.com/download 에서 macOS 앱 설치 후 실행

# 2. 모델 받기 (약 6GB)
ollama pull qwen3.5:9b        # 태그가 없으면 `ollama list`/ollama.com/library에서 확인 후 .env 수정
ollama create tax-qwen3.5:9b -f ollama/Modelfile   # 컨텍스트 8K 버전 (기본 4096은 프롬프트가 잘림)

# 3. 의존성 설치 + 테스트
cd ~/projects/tax-labor-assistant
cp .env.example .env
uv sync
uv run pytest

# 4. 법령 원문 준비 + 색인 (최초 실행 시 임베딩 모델 약 2GB 다운로드)
#    law.go.kr에서 법령 본문을 PDF로 저장해 data/raw/에 넣은 뒤 (data/raw/README.md 참고)
uv run python -m app.rag.pdf_to_md
uv run python -m app.rag.ingest

# 5. 실행 (터미널 2개)
uv run uvicorn app.main:app --reload
uv run streamlit run ui/streamlit_app.py

# 6. 평가
uv run python -m eval.run_eval              # 에이전트 (도구 선택·수치·지연)
uv run python -m eval.run_retrieval_eval    # 검색 방식 비교 (dense / hybrid / hybrid_rerank)
```

> ⚠️ Qdrant 로컬 모드는 한 프로세스만 폴더를 열 수 있다. `ingest`는 API 서버를 끈 상태에서 실행할 것.

## 클라우드 모드 (Modal + vLLM, 선택)

```bash
uv sync --group deploy
uv run modal setup                                          # 브라우저로 Modal 계정 연결 (GPU는 결제 수단 등록 필요)
uv run modal secret create tax-labor-vllm-key VLLM_API_KEY=<긴 무작위 문자열>
uv run modal deploy deploy/modal_vllm.py                    # 출력되는 https://...modal.run 주소 확인
# .env.modal (git 제외): LLM_BACKEND=vllm / LLM_BASE_URL=<주소>/v1 / LLM_MODEL=tax-qwen3.5-9b / LLM_API_KEY=<위 키>
set -a; source .env.modal; set +a; uv run python -m eval.run_eval --label modal
```

- 주소는 공개되지만 vLLM `--api-key`로 키 없는 요청은 401로 막는다 (Modal 공식 예제는 인증 없이 열어 두므로 그대로 쓰지 말 것).
- thinking 끄기 형식이 백엔드마다 달라 `app/llm.py`가 맞춰 보낸다 (Ollama `reasoning_effort`, vLLM `chat_template_kwargs.enable_thinking`).

## 관측 (Langfuse 셀프호스팅, 선택)

```bash
# Docker 필요 (macOS는 OrbStack 권장)
python deploy/langfuse/make_env.py                          # 무작위 비밀값 + 관리자 계정·API 키 자동 생성
cd deploy/langfuse && docker compose up -d                  # http://localhost:3000 (포트는 모두 127.0.0.1에만 열림)
uv sync --group observe
# 앱 .env에 LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST=http://localhost:3000
```

질문 1건이 trace 1개로, 그 안에 LLM 호출(프롬프트·토큰·지연)과 도구 실행(인자·결과)이 기록된다. 키가 없으면 관측만 꺼지고 앱은 그대로 동작한다.
`deploy/langfuse/docker-compose.yml`은 공식 파일 원본이고, 포트를 로컬에만 여는 것과 ai-gateway 끄기는 `docker-compose.override.yml`에 있다.
Langfuse 서버 v4는 예전 조회 API(`/api/public/traces`)를 막아 두어 Python SDK v5(`/api/public/v2/...`)를 쓴다.

## 평가

`eval/cases.jsonl` **50문항** (법령 17, 주휴수당 7, 가산수당 7, 최저임금 6, 4대보험 5, 되묻기 4, 근로계약서 4).
정답 금액은 계산 함수로 뽑았고, 문항마다 다음을 본다.

- **도구**: 맞는 도구를 불렀는지. 되묻기 문항은 계산 도구를 부르지 않고 빠진 정보(근로자 수, 시급 등)를 물어야 통과
- **수치·키워드**: 정답 금액이 답변에 있는지 ("215만 6,880원", "5만 6천 8백 80원" 표기도 인정)
- **금지어**: 이전에 관찰된 틀린 설명 (예: "최저임금은 근로자 수에 따라 다르다")
- **문서**: 근로계약서가 만들어져야 하는 문항에서 실제로 만들어졌는지

### 로컬 vs 클라우드 (같은 Qwen3.5-9B, 50문항, 2026-12-14)

| 실행 환경 | 모델 형태 | 통과율 | 도구 정확도 | p50 | p90 | 50문항 총 소요 |
|---|---|---|---|---|---|---|
| 로컬 Ollama (M5 Pro 24GB) | 4비트(nvfp4) | 94~98% (2회) | 100% | **5.5~6.0초** | 11~12초 | **5~6분** |
| Modal vLLM 0.21 (L40S), CUDA graph 끔 | 원본 bf16 | 100% | 100% | 13.6초 | 25.8초 | 12분 51초 |
| **Modal vLLM 0.21 (L40S), CUDA graph 켬 (채택)** | 원본 bf16 | 94% | 98% | **9.1초** | **14.1초** | **8분 15초** |

- CUDA graph를 켜면(`FAST_BOOT=False`) p50이 13.6초 → 9.1초로 줄었다. 통과율 차이(100% vs 94%)는 같은 가중치에서 실행마다 생기는 흔들림이다 (CUDA graph는 계산 결과를 바꾸지 않는다).
  그래도 로컬보다 느린 데에는 한국↔미국 동부 왕복(질문당 LLM 호출 2번)이 더해진다.
- 양자화: 로컬 4비트 94~98%, 클라우드 원본 94~100%로, 이 평가셋에서는 뚜렷한 차이를 확인하지 못했다.
- 콜드 스타트: 첫 배포 307초(모델 19GB 다운로드 포함), 이후 226초(Modal 볼륨에 캐시된 모델). 5분간 요청이 없으면 꺼진다.
- 발견: "3년 근무 직원 연차 며칠?"에 모델이 직접 계산해 **20일**(정답 16일)로 답했다. 연차 계산 도구가 없어 LLM이 계산한 것으로, 도구 추가가 필요하다.

### 모델 비교 (2026-12-14)

| 모델 (모두 컨텍스트 8K, thinking은 도구 선택만) | 크기 | 통과율 | 도구 정확도 | p50 | p90 | 최대 | 50문항 총 소요 |
|---|---|---|---|---|---|---|---|
| **tax-qwen3.5:9b (채택)** | 7.6GB | **94~98%** | **100%** | 5.5~6.0초 | 11~12초 | 12초 | **5분** |
| tax-qwen3.5:4b | 4.0GB | 88% | 98% | 5.5초 | 13.4초 | **609초** | 15분 35초 |
| tax-gemma4:e4b | 9.4GB | 86% | 92% | 5.9초 | 9.8초 | 11초 | 5분 9초 |

> Apple M5 Pro 24GB · Ollama · 모델 하나씩 단독 실행 (다른 GPU 프로그램이 없는지 10초마다 감시). 9B는 두 번 돌려 94%와 98%가 나왔고, 4B·gemma4는 한 번씩 돌렸다.

- **qwen3.5:4b**: 평소 속도(p50)가 9B와 같아 작은 모델의 이점이 없다. "근로계약서 만들어줘" 한 문항에서 thinking이 끝나지 않아 **10분** 걸렸고,
  "5인 미만은 근로계약서 작성 의무가 없다"(틀림, 제17조는 모든 사업장 적용) 같은 위험한 오답이 나왔다.
- **gemma4:e4b**: 계산 질문을 법령 검색으로 답하거나 법령 질문을 검색 없이 답하는 등 도구 선택이 흔들렸고,
  4인 사업장 야간근로에 "50% 가산해야 한다"고 답했다(5인 미만은 가산 의무 없음).
- **qwen3.5:9b 남은 오류**: 연장근로 한도를 "주 13시간, 총 53시간"으로 답한 환각(법은 12시간·52시간)이 한 번 나왔다.
  같은 모델도 실행마다 1~3문항이 달라진다.

평가하며 고친 것
- 4대보험: 사업장 규모를 되묻고 "건강보험료율이 규모에 따라 다르다"고 틀리게 설명 → 도구 설명에 "규모는 고용보험 사업주분에만 영향, 모르면 생략" 명시
- 근로계약서: "다온마트(대전 서구)"를 통째로 사업장 이름에 넣고 근무 장소를 비움 → 코드에서 "이름(지역)"을 나눔
- 주휴수당: 결근 언급이 없는데 LLM이 '개근 안 함'을 넣고, "개근했다면 × 8시간"으로 금액을 지어냄(정답 3시간분) →
  결근을 말했을 때만 false로 넣게 하고, 도구가 "개근했다면 받을 금액"도 함께 계산해 준다
- 채점: 결과를 본 뒤 기준을 넓힌 문항은 1개(minwage-40h-220, 답은 맞았는데 최저 월급 대신 최저 시급을 근거로 듦). 그 뒤로는 기준을 바꾸지 않았다

<details><summary>이전 기록 (평가셋 10문항)</summary>

| 모델 | 도구 정확도 | 수치 포함률 | p50 |
|---|---|---|---|
| qwen3.5:9b (컨텍스트 4K, thinking 전부) | 100% | 90~100% | 13.2초 |
| tax-qwen3.5:9b (8K, thinking은 도구 선택만) | 100% | 90% | 5.9초 |

컨텍스트 4K에서는 프롬프트 앞부분이 잘렸고, 8K 모델과 thinking 분리로 13.2초 → 5.9초가 됐다 (2026-11-29).
</details>

### 검색 방식 비교

`eval/run_retrieval_eval.py`: 정답 조문을 상위 몇 위에 올리는지 (법령 원문 4개 + 시드 요약 = 청크 328개, 16문항).

| 검색어 | 방식 | 1위 정답 | 3위 안 정답 | MRR | 지연 |
|---|---|---|---|---|---|
| 사용자 말투 그대로 | **dense (채택)** | **88%** | **100%** | **0.938** | 15ms |
| | hybrid (dense + BM25, RRF) | 75% | 88% | 0.827 | 15ms |
| | hybrid + 리랭커 | 75% | 88% | 0.844 | 약 3초 |
| 에이전트 LLM이 다시 쓴 검색어 | **dense (채택)** | **94%** | **100%** | **0.958** | 21ms |
| | hybrid | 81% | 88% | 0.856 | 17ms |
| | hybrid + 리랭커 | 75% | 81% | 0.812 | 수 초 |

"마지막 월급"(정답: 금품 청산), "근로계약서 꼭 써야 하나요"(정답: 근로조건의 명시)처럼 사장님 말투와 법률 용어가 달라
키워드 검색(BM25)이 엉뚱한 조문을 올렸다. 리랭커(dragonkue/bge-reranker-v2-m3-ko)는 느리고 순위도 개선하지 못했다.
하이브리드·리랭커는 `SEARCH_MODE` 설정으로 남겨 두었다.

## 로드맵

- [x] 1일차: 계산 도구 + 단위 테스트, RAG 파이프라인, 에이전트 루프, API/UI 골격
- [x] 2일차: 법령 원문 수집(law.go.kr PDF → 조문 단위 Markdown), 하이브리드 검색(BM25) + 한국어 리랭커 비교 → dense 채택
- [x] 3일차: 근로계약서 생성 도구, 빠진 정보 되묻기 흐름
- [x] 4일차: 응답 속도 개선 (컨텍스트 8K, thinking 분리: 13.2초 → 5.9초)
- [ ] 이후: 구조화 출력(guided decoding)으로 도구 호출 안정화, 모델 라우팅
- [x] 5일차: 평가셋 50개로 확장, 모델 비교 (qwen3.5 9B/4B, gemma4 e4b) → 9B 유지
- [x] 6일차: vLLM + Modal 배포(API 키, 유휴 종료), Langfuse 셀프호스팅 관측 → 로컬 vs 클라우드 비교
- [ ] 이후: 연차 일수 계산 도구, 9B 환각(연장근로 한도) 대응
- [ ] 7일차: 문서화, 데모 GIF
- [ ] 이후: 도메인 LoRA 파인튜닝, 세무(부가세·원천세) 도구 확장

## 주의

본 서비스의 답변은 참고용이며 법률 자문이 아니다. 요율·최저임금 등 기준값은 [`app/tools/rates.py`](app/tools/rates.py)에서 관리하며 매년 갱신이 필요하다.
