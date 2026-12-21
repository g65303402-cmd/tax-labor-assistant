"""공개 데모: Streamlit 화면 + FastAPI 서버를 Modal CPU 컨테이너 하나에 띄운다.

구성
  인터넷 ─▶ [Modal 프록시] ─▶ Streamlit(0.0.0.0:8501, 공개 주소) ─▶ FastAPI(127.0.0.1:8000, 컨테이너 안에서만)
                                                                      └▶ vLLM(deploy/modal_vllm.py, GPU, 프록시 인증)
  - API는 컨테이너 밖으로 열지 않는다. UI는 환경변수 API_URL=http://127.0.0.1:8000 으로 API를 부른다.
  - 임베딩 모델(KURE-v1)과 Qdrant 색인(storage/qdrant)은 이미지 빌드 때 만들어 넣는다.
    컨테이너가 켜질 때 내려받거나 색인을 만들지 않으므로 화면은 몇 초 안에 뜬다.
  - CPU 메모리 스냅샷에는 torch·sentence-transformers 같은 무거운 라이브러리 import만 담는다.
    앱 설정(app.config, 시크릿 값)은 스냅샷 뒤에 읽어 시크릿을 바꿔도 다시 배포 없이 반영되게 한다.

준비 (한 번)
  1) deploy/modal_vllm.py 를 먼저 배포하고 주소를 확인한다.
  2) 데모용 시크릿을 만든다 (값은 본인 것으로. Langfuse 키는 넣지 않는다 → 관측 꺼짐):
     uv run modal secret create tax-labor-demo-env \\
       LLM_BACKEND=vllm LLM_BASE_URL=https://<워크스페이스>--tax-labor-vllm-serve.modal.run/v1 \\
       LLM_MODEL=tax-qwen3.5-9b LLM_API_KEY=<VLLM_API_KEY와 같은 값> \\
       MODAL_PROXY_KEY=<wk-...> MODAL_PROXY_SECRET=<ws-...> LLM_TIMEOUT_S=180
배포
  uv run modal deploy deploy/modal_app.py      # 출력되는 https://<워크스페이스>--tax-labor-demo(.<리전>).modal.run 이 공개 주소

비용·보안
- 기본은 scale to zero(MIN_CONTAINERS=0): 방문자가 없으면 SCALEDOWN_MINUTES 뒤 꺼져 과금이 멈춘다.
  항상 켜 두려면 MIN_CONTAINERS=1 (CPU 2코어·4GiB 기준 월 약 90달러). GPU 쪽은 별도.
- MAX_CONTAINERS=1: CPU 컨테이너 1대 (Streamlit 세션·다운로드가 컨테이너 메모리에 있어 2대면 깨질 수 있음).
- 화면 주소는 누구나 열 수 있다. 질문 1건마다 GPU(L40S)가 깨어나므로 질문 횟수 제한은 앱에서 걸 것.
- Streamlit 프로세스에는 LLM 키·프록시 토큰을 넘기지 않는다 (API 스레드만 사용).
"""
import os
import subprocess
import threading
import time
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent  # 로컬 프로젝트 루트
REMOTE_ROOT = "/root/project"  # 컨테이너 안 프로젝트 루트 (app.config.ROOT가 여기로 잡힌다)
EMBED_MODEL = "nlpai-lab/KURE-v1"  # app/config.py embed_model 기본값과 같게 유지
API_PORT = 8000
UI_PORT = 8501
MIN_CONTAINERS = 0  # 0 = 사용할 때만 과금(scale to zero). 1로 바꾸면 화면이 항상 즉시 뜬다 (상시 과금)
MAX_CONTAINERS = 1  # 1대: Streamlit 세션·다운로드 파일이 컨테이너 메모리에 있어 2대면 재접속 때 깨질 수 있다 (QA)
SCALEDOWN_MINUTES = 5
UI_SNAPSHOT = True  # CPU 메모리 스냅샷(라이브러리 import만). 복원 문제가 보이면 False로 바꿔 다시 배포
MINUTES = 60
SECRET_NAME = "tax-labor-demo-env"
# Streamlit 프로세스에 넘기지 않을 환경변수 (API 스레드만 쓰는 비밀값)
# NTS_SERVICE_KEY(사업자번호 조회)는 데모 시크릿에 넣지 않는다 (데모는 샘플 번호만, 외부 호출 없음). 실수로 넣어도 UI에는 안 넘긴다
_SECRET_KEYS = ("LLM_API_KEY", "MODAL_PROXY_KEY", "MODAL_PROXY_SECRET", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY",
                "NTS_SERVICE_KEY")

# 버전은 uv.lock과 맞춘다. torch는 CPU 전용 휠로 받아 이미지를 수 GB 줄인다 (CUDA 라이브러리 불필요)
demo_image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install("torch==2.15.0", index_url="https://download.pytorch.org/whl/cpu")
    .uv_pip_install(
        "sentence-transformers==6.3.0",
        "transformers==5.24.1",
        "qdrant-client==1.20.0",
        "fastapi==0.165.0",
        "uvicorn[standard]==0.54.0",
        "pydantic-settings==2.16.3",
        "httpx==0.29.0",
        "openai==3.60.0",
        "streamlit==1.67.0",
        "rank-bm25==0.2.2",
        "pypdf==7.3.1",
        "fpdf2==2.9.0",
        "python-docx==1.2.0",
    )
    .env({"HF_HOME": "/root/hf", "PYTHONPATH": REMOTE_ROOT, "TOKENIZERS_PARALLELISM": "false"})
    # 임베딩 모델을 이미지에 굽는다 (컨테이너 시작 때 Hugging Face에서 받지 않음)
    .run_commands(f"python -c \"from sentence_transformers import SentenceTransformer; SentenceTransformer('{EMBED_MODEL}')\"")
    # 색인 생성에 필요한 코드·법령 원문만 먼저 복사하고 빌드 때 Qdrant 색인을 만든다 (app/ 코드가 바뀌면 다시 만든다)
    .add_local_dir(ROOT / "app", f"{REMOTE_ROOT}/app", copy=True, ignore=["**/__pycache__"])
    .add_local_dir(ROOT / "data" / "raw", f"{REMOTE_ROOT}/data/raw", copy=True, ignore=["*.pdf"])
    .run_commands(f"cd {REMOTE_ROOT} && python -m app.rag.ingest")
    # 실행 중에는 인터넷에서 모델을 찾지 않는다 (구운 파일만 사용)
    .env({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
    # 공개 데모 남용 방지 (app/quota.py): 카운터는 Modal Dict에 두어 컨테이너 재시작·추가로 초기화되지 않는다 (보안 감사 높음)
    # - 하루 전체 100개, 방문자(IP)별 하루 10개, 세션당 5개(화면 안내용). 한국 시간 자정 초기화
    # - LLM_MAX_TOKENS는 넣지 않는다: 법령 검색 뒤 두 번째 호출의 프롬프트가 약 4,500토큰이라 4096을 더하면
    #   vLLM 컨텍스트 8192를 넘겨 400으로 거절된다 (QA 실측). GPU 점유는 하루 한도와 LLM_TIMEOUT_S로 제한한다.
    .env({
        # 컨테이너 기본 시간대는 UTC라 date.today()가 한국 오전 9시 전엔 어제가 된다 (세무 일정·계약서 날짜).
        # tzdata 없이도 동작하는 POSIX 표기. 한국은 서머타임이 없어 KST-9로 충분하다
        "TZ": "KST-9",
        "DEMO_MODE": "true",  # 직원·급여 API를 세션별 메모리 저장소(가상 직원)로 (DB 파일 없음)
        "DEMO_SESSION_LIMIT": "5",
        "DEMO_DAILY_LIMIT": "100",
        "DEMO_IP_DAILY_LIMIT": "10",
        "DEMO_QUOTA_DICT": "tax-labor-demo-quota",
    })
    # 화면·글꼴·테마는 자주 바뀌므로 마지막에 붙인다 (재빌드 없이 배포 때 반영)
    .add_local_dir(ROOT / "ui", f"{REMOTE_ROOT}/ui", ignore=["**/__pycache__"])
    .add_local_dir(ROOT / "assets" / "fonts", f"{REMOTE_ROOT}/assets/fonts")
    # 세무 도구 데이터 (간이세액표 CSV, 공휴일). 원본 PDF는 넣지 않는다
    .add_local_dir(ROOT / "data" / "tax", f"{REMOTE_ROOT}/data/tax", ignore=["*.pdf"])
    .add_local_file(ROOT / ".streamlit" / "config.toml", f"{REMOTE_ROOT}/.streamlit/config.toml")
)

with demo_image.imports():
    # 스냅샷에 담길 무거운 import. 앱 모듈(app.*)은 설정·시크릿을 읽으므로 여기서 import하지 않는다
    import sentence_transformers  # noqa: F401
    import torch  # noqa: F401
    import uvicorn

app = modal.App("tax-labor-demo")


def _wait_port(port: int, timeout_s: float = 60) -> None:
    """127.0.0.1:port 가 열릴 때까지 기다린다."""
    import socket

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"{port} 포트가 {timeout_s}초 안에 열리지 않았습니다")


def _preload_rag() -> None:
    """첫 질문이 느려지지 않게 임베딩 모델·Qdrant를 백그라운드에서 미리 올린다 (GPU 콜드 스타트와 겹쳐 숨겨진다)."""
    from app.rag.embedder import embed
    from app.rag.retriever import get_qdrant

    get_qdrant()
    embed(["워밍업"])


@app.cls(
    image=demo_image,
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    cpu=2,
    memory=4096,  # KURE-v1(fp32 약 2.3GB) + torch + Streamlit
    min_containers=MIN_CONTAINERS,
    max_containers=MAX_CONTAINERS,
    scaledown_window=SCALEDOWN_MINUTES * MINUTES,
    timeout=60 * MINUTES,  # Streamlit 웹소켓 연결이 오래 유지되도록
    enable_memory_snapshot=UI_SNAPSHOT,
)
@modal.concurrent(max_inputs=100)  # Streamlit은 접속자마다 웹소켓 1개
class Demo:
    @modal.enter(snap=False)
    def start_api(self) -> None:
        """FastAPI를 같은 프로세스의 스레드로 127.0.0.1에만 띄운다 (외부 비공개)."""
        from app.config import settings
        from app.main import app as api  # 스냅샷 복원 뒤라 현재 시크릿 값으로 설정을 읽는다

        if not settings.demo_mode:  # 공개 컨테이너가 직원 DB 파일을 만들거나 Host 검사로 막히지 않게
            raise RuntimeError("공개 데모는 DEMO_MODE=true로 실행해야 합니다.")

        self.api_server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=API_PORT, log_level="warning"))
        threading.Thread(target=self.api_server.run, daemon=True).start()
        threading.Thread(target=_preload_rag, daemon=True).start()
        _wait_port(API_PORT)

    @modal.web_server(port=UI_PORT, startup_timeout=2 * MINUTES, label="tax-labor-demo")
    def ui(self) -> None:
        """공개 화면. 프록시 뒤에서 웹소켓이 동작하도록 CORS·XSRF 검사를 끈다 (Modal Streamlit 예제와 같음)."""
        env = {k: v for k, v in os.environ.items() if k not in _SECRET_KEYS}
        env["API_URL"] = f"http://127.0.0.1:{API_PORT}"
        cmd = [
            "streamlit", "run", "ui/streamlit_app.py",
            # .streamlit/config.toml의 address=127.0.0.1(로컬 보호용)을 덮어써 Modal 프록시가 닿게 한다
            "--server.address", "0.0.0.0",
            "--server.port", str(UI_PORT),
            "--server.headless", "true",
            "--server.enableCORS", "false",
            "--server.enableXsrfProtection", "false",
            "--browser.gatherUsageStats", "false",
        ]
        self.ui_process = subprocess.Popen(cmd, cwd=REMOTE_ROOT, env=env)

    @modal.exit()
    def stop(self) -> None:
        self.api_server.should_exit = True
        self.ui_process.terminate()
