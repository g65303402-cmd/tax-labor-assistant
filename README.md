# 🧾 사장님 세무·노무 AI 비서

직원 2~5명을 둔 소상공인을 위한 **로컬 LLM 노무 상담 에이전트**.
"주휴수당 얼마야?", "4명인데 연차 줘야 돼?", "알바 근로계약서 만들어줘" 같은 질문에 **함수로 계산한 정확한 값**과 **법 조문 근거**를 함께 답한다.

![데모: 주휴수당 계산, 근로계약서 작성, 5인 미만 연차 판단](docs/images/demo.gif)

<sub>실제 앱을 `scripts/record_demo.py`(Playwright)로 조작해 녹화했다. 답변은 로컬 Qwen3.5-9B가 그때그때 생성한 것이다.</sub>

## 핵심 결과

| 지표 | 결과 | 근거 |
|---|---|---|
| 에이전트 평가 통과율 | **94~98%** (56문항 최신 96%, 실행마다 1~3문항 차이) | 도구·정답 수치·금지어·문서 생성을 모두 만족해야 통과 |
| 도구 선택 정확도 | **96~100%** (최신 100%) | 계산 질문은 계산 도구, 법령 질문은 검색, 정보가 빠지면 되묻기 |
| 법령 검색 hit@1 | **88~94%** (hit@3 100%) | 법령 원문 4개, 328청크 |
| 응답 시간 (p50) | **5.4~6.1초** (로컬 M5 Pro) / 9.1초 (Modal L40S) | 질문당 LLM 호출 2번 |
| 알려진 오답 재발 | **0건** (금지어 검사) | "5인 미만은 퇴직금 의무 없음" 등 과거 오답이 나오면 실패 처리 |

자세한 수치와 실패 사례는 [평가 기록](docs/evaluation.md), 각 선택의 이유는 [설계 판단 기록](docs/decisions.md)에 있다.

## 무엇을 하나

- **계산 도구 7개**: 주휴수당, 최저임금 위반 여부, 4대보험(근로자·사업주), 연장·야간·휴일 가산수당, 연차 일수, 퇴직금(대상·금액·지급 기한), 근로계약서 생성
- **5인 미만 규칙**: 가산수당·연차는 빠지고 퇴직금·주휴·최저임금은 그대로인 소상공인 사업장 규칙을 도구가 판단
- **법령 RAG**: 근로기준법·시행령·최저임금법·퇴직급여법 원문을 조문 단위로 검색해 근거로 인용 (시행 예정 개정 조문은 따로 표시)
- **되묻기**: 근로자 수·시급·근속 기간처럼 답이 달라지는 정보가 없으면 계산하지 않고 묻는다
- **근로계약서**: 고용노동부 표준 양식 구성으로 작성, 휴게시간·최저임금·주 52시간 위반을 경고, 여러 턴에 나눠 말해도 입력값 유지, `.md` 내려받기
- **로컬 모드 기본**: LLM·임베딩·관측까지 컴퓨터 안에서 실행 (급여·인사 데이터가 나가지 않음). 원하면 Modal 클라우드 GPU로 전환

## 구조

```mermaid
flowchart LR
    U[사용자] --> UI[Streamlit UI]
    UI --> API[FastAPI /chat]
    API --> AG[에이전트 루프<br/>최대 5스텝]
    AG -->|1. 도구 선택<br/>thinking 켬| LLM
    AG -->|3. 답변 작성<br/>thinking 끔| LLM
    subgraph LLM[LLM 백엔드]
        OL[Ollama · Qwen3.5-9B 4비트<br/>로컬, 기본]
        VL[vLLM on Modal L40S<br/>bf16, 선택]
    end
    AG -->|2. 실행| T[계산 도구 7개<br/>app/tools]
    AG -->|2. 실행| R[search_law<br/>KURE-v1 + Qdrant]
    AG -.->|trace| LF[Langfuse<br/>셀프호스팅]
    T -->|계약서 본문은 LLM을 거치지 않음| UI
```

- LLM은 **도구를 고르고 결과를 설명만** 한다. 금액·일수·시간과 그 계산 근거 문장은 도구가 만든다.
- 근로계약서처럼 길고 정확해야 하는 문서는 LLM이 다시 쓰지 않도록 도구 출력을 화면에 바로 보낸다.

## 설계에서 내린 판단 (요약)

| 판단 | 근거 |
|---|---|
| 계산과 계산 근거 문장은 도구가 만든다 | LLM이 설명을 쓰면 "3년 = 연차 20일"(정답 16일), "휴게시간"(주휴시간), "5인 미만은 퇴직금 없음", 없는 조문("근로기준법 제82조") 같은 오류가 났다 |
| 컨텍스트 8K + thinking은 도구 선택에만 | 4K에서는 프롬프트가 잘렸고, thinking을 다 끄면 도구 정확도 100% → 70%. 13.2초 → 6초대 |
| 하이브리드 검색·리랭커를 버리고 dense | 사장님 말투와 법률 용어가 달라 BM25가 방해 (hit@1 88% vs 75%) |
| 9B 유지 (4B·gemma4 탈락) | 4B는 한 문항 10분 멈춤과 위험한 오답, gemma4는 도구 선택 86% |
| 대화 상태는 코드가 관리 | 2턴째에 LLM이 1턴의 계약 조건을 잊었다 |
| 클라우드 엔드포인트에 API 키 | Modal 공식 예제는 인증 없이 공개라 누구나 GPU 비용을 쓸 수 있다 |

## 기술 스택

| 역할 | 선택 |
|---|---|
| LLM | Qwen3.5-9B — 로컬 Ollama(4비트 nvfp4, 컨텍스트 8K) / 클라우드 vLLM 0.21 on Modal L40S(bf16) |
| 임베딩·벡터 DB | nlpai-lab/KURE-v1, Qdrant 로컬 모드 |
| API·UI | FastAPI, Streamlit |
| 관측 | Langfuse v4 셀프호스팅 (docker compose, 포트는 127.0.0.1에만) |
| 평가·테스트 | 자체 평가 스크립트(56문항, 검색 16문항), pytest 82개 |

## 실행하기 (macOS)

```bash
# 1. 도구: uv (https://astral.sh/uv), Ollama 앱 (https://ollama.com/download)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. 모델 (약 7.6GB) + 컨텍스트 8K 버전
ollama pull qwen3.5:9b
ollama create tax-qwen3.5:9b -f ollama/Modelfile

# 3. 의존성 + 테스트
cp .env.example .env
uv sync && uv run pytest

# 4. 법령 색인: law.go.kr에서 법령 본문을 PDF로 받아 data/raw/에 둔 뒤 (data/raw/README.md)
uv run python -m app.rag.pdf_to_md && uv run python -m app.rag.ingest

# 5. 실행 → http://localhost:8501
./start.sh

# 6. 평가
uv run python -m eval.run_eval              # 에이전트 56문항
uv run python -m eval.run_retrieval_eval    # 검색 방식 비교
```

선택 기능:
- **클라우드 모드(Modal + vLLM)**: [`deploy/modal_vllm.py`](deploy/modal_vllm.py) 위쪽 주석의 4단계 (계정 연결 → API 키 secret → 배포 → `.env.modal`)
- **관측(Langfuse)**: Docker(OrbStack) 설치 후 `python deploy/langfuse/make_env.py && cd deploy/langfuse && docker compose up -d`,
  출력된 키를 `.env`에 넣으면 http://localhost:3000 에 질문별 trace가 쌓인다. 키가 없으면 관측만 꺼진다.
- **데모 GIF 다시 만들기**: 앱을 띄우고 `uv run playwright install chromium && uv run python scripts/record_demo.py`

> Qdrant 로컬 모드는 한 프로세스만 색인 폴더를 열 수 있다. `ingest`와 평가는 API 서버를 끈 상태에서 실행한다.

## 한계와 다음 단계

- 같은 모델도 실행마다 1~3문항 결과가 달라진다. 연장근로 한도를 "53시간"(법은 52시간)으로 답한 환각이 한 번 있었다.
- 모델은 "5인 미만은 퇴직금 의무가 없다"(틀림)고 알고 있다. 퇴직금 도구와 금지어로 막았지만, 도구가 없는 영역에서는 비슷한 사전 지식 오류가 나올 수 있다.
- 별표(예: 5인 미만 적용 조항을 정한 시행령 [별표 1])는 법령 PDF에 내용이 없어 직접 쓴 요약본에 의존한다.
- 법제처 Open API는 인증 문제로 쓰지 못해 PDF를 수동으로 받아야 한다.
- 다음: 구조화 출력(guided decoding)으로 도구 호출 안정화, 세무(부가세·원천세) 도구, 도메인 LoRA 비교

<details><summary>개발 일지</summary>

| 단계 | 내용 |
|---|---|
| 1일차 | 계산 도구 + 단위 테스트, RAG, 에이전트 루프, API/UI 골격 |
| 2일차 | 법령 원문 PDF → 조문 단위 Markdown, BM25 하이브리드·리랭커 비교 → dense 채택 |
| 3일차 | 근로계약서 생성 도구, 되묻기, 입력값 보관 |
| 4일차 | 컨텍스트 8K, thinking 분리 (13.2초 → 5.9초) |
| 5일차 | 평가셋 50문항, 모델 비교 (qwen3.5 9B/4B, gemma4) |
| 6일차 | Modal vLLM 클라우드 모드, Langfuse 셀프호스팅 관측 |
| 추가 | 연차 계산 도구 (평가에서 찾은 "3년 = 20일" 오답 해결) |
| 추가 | 퇴직금 도구 + 금지어 검사 ("5인 미만은 퇴직금 없음" 오답 해결) |
| 7일차 | 문서 정리, 데모 GIF 자동 녹화 |
</details>

## 주의

답변은 참고용이며 법률 자문이 아니다. 최저임금·보험요율 등 기준값은 [`app/tools/rates.py`](app/tools/rates.py)에서 관리하며 매년 갱신해야 한다.
