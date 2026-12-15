"""Modal(서버리스 GPU)에 vLLM으로 Qwen3.5-9B를 띄운다. OpenAI 호환 API라 앱 코드는 설정만 바꾸면 된다.

콜드 스타트 줄이기: GPU 메모리 스냅샷 (Modal 알파 기능)
  처음 켤 때 vLLM을 끝까지 띄우고(가중치 로드 + torch.compile + CUDA graph 캡처) 짧게 워밍업한 뒤
  sleep 모드(level 1: 가중치를 CPU 메모리로 내리고 KV 캐시를 비움)로 재운 상태를 Modal이 통째로 저장한다.
  다음 콜드 스타트부터는 저장본을 복원하고 /wake_up 만 부르면 되므로 수 분 → 수십 초로 줄어든다.
  CUDA graph도 스냅샷에 들어가므로 --enforce-eager 없이(생성 속도 유지) 빠르게 켜진다.
  - 스냅샷은 `modal deploy` 한 앱에서만 만들어진다 (`modal run`/`modal serve`에는 적용 안 됨).
  - 배포 직후 처음 2~3번의 콜드 스타트는 스냅샷을 만드느라 예전처럼 오래 걸린다 (GPU 종류별로 따로 만든다).
  - 코드·설정을 바꿔 다시 배포하면 스냅샷을 새로 만든다.
  - 문제가 생기면 GPU_SNAPSHOT=False 로 바꿔 배포하면 예전 방식(매번 전체 부팅)으로 돌아간다.
  참고: https://modal.com/docs/guide/memory-snapshot , https://modal.com/docs/examples/vllm_snapshot

준비 (한 번)
  uv run modal setup                                   # 브라우저로 Modal 계정 연결
  uv run modal secret create tax-labor-vllm-key VLLM_API_KEY=<임의의 긴 문자열>
배포
  uv run modal deploy deploy/modal_vllm.py             # 출력되는 https://<워크스페이스>--tax-labor-vllm-serve.modal.run
앱에서 쓰기 (.env 또는 Modal 시크릿 tax-labor-demo-env)
  LLM_BACKEND=vllm
  LLM_BASE_URL=https://<위 주소>/v1
  LLM_MODEL=tax-qwen3.5-9b
  LLM_API_KEY=<위 VLLM_API_KEY와 같은 값>
프록시 인증 토큰 (필수: 없으면 요청이 컨테이너 앞 Modal 프록시에서 거부된다)
  Modal 대시보드 → Settings → Proxy Auth Tokens 에서 토큰을 만든다.
  MODAL_PROXY_KEY=<토큰 ID(wk-...)>, MODAL_PROXY_SECRET=<토큰 시크릿(ws-...)> 으로 넣는다.
  앱은 이 값을 Modal-Key / Modal-Secret 헤더로 보낸다 (VLLM_API_KEY 인증과 별개로 이중 방어).

비용·보안
- 요청이 없으면 SCALEDOWN_MINUTES 뒤 컨테이너가 꺼져 GPU 과금이 멈춘다 (scale to zero, min_containers 없음).
- requires_proxy_auth=True: Modal-Key/Modal-Secret 헤더가 없는 요청은 Modal 프록시가 앞단에서 거부해 GPU가 깨어나지 않는다.
- max_containers=1: 동시에 켜지는 GPU를 1대로 제한해 비용 폭주를 막는다.
- sleep/wake_up 을 쓰려고 VLLM_SERVER_DEV_MODE=1 을 켠다. 이때 개발용 엔드포인트(/sleep, /wake_up 등)가 열리지만
  프록시 인증 토큰이 있어야만 닿는다. 토큰은 데모 앱 시크릿에만 넣고 공개하지 말 것.
- VLLM_API_KEY는 스냅샷 시점의 값이 저장된다. 키를 바꾸면 반드시 다시 배포할 것 (새 스냅샷 생성).
- 질문 내용이 본인 Modal 계정의 GPU 컨테이너로 간다. 실제 급여·인사 데이터는 로컬(Ollama) 모드로 쓸 것.
"""
import os
import subprocess
import time

import modal

MODEL_NAME = "Qwen/Qwen3.5-9B"  # Apache-2.0, 9.65B 파라미터, bf16 약 19GB
MODEL_REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"  # 재현성을 위해 커밋 고정
SERVED_MODEL_NAME = "tax-qwen3.5-9b"
GPU = "L40S"  # 48GB: bf16 가중치 19GB + KV 캐시. 24GB GPU(L4·A10G)는 여유가 없다
MAX_MODEL_LEN = 8192  # 로컬 ollama/Modelfile과 같은 컨텍스트
MAX_NUM_SEQS = 16  # 동시 처리 시퀀스 수. 데모라 작게 잡아 CUDA graph 캡처·워밍업 시간을 줄인다 (@modal.concurrent와 맞춤)
SCALEDOWN_MINUTES = 5
GPU_SNAPSHOT = True  # GPU 메모리 스냅샷 + vLLM sleep 모드로 콜드 스타트 단축 (Modal 알파 기능). False면 매번 전체 부팅
FAST_BOOT = False  # True: --enforce-eager(CUDA graph 끔). 스냅샷을 쓰면 graph도 복원되므로 False 유지 권장
VLLM_PORT = 8000
MINUTES = 60
URL_LABEL = "tax-labor-vllm-serve"  # 주소를 예전(함수 serve) 배포와 같게 유지: https://<워크스페이스>--tax-labor-vllm-serve.modal.run

vllm_image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    # Modal 공식 vLLM 예제(2026)와 같은 버전. Qwen3.5 파서가 안 맞으면 여기부터 올린다
    .uv_pip_install("vllm==0.21.0", "transformers==5.8.1")
    .env(
        {
            "HF_XET_HIGH_PERFORMANCE": "1",
            "VLLM_SERVER_DEV_MODE": "1",  # /sleep, /wake_up 엔드포인트 활성화 (스냅샷에 필요)
            "TORCHINDUCTOR_COMPILE_THREADS": "1",  # torch.compile 이 스냅샷과 충돌하지 않게 (Modal 예제 권장)
            "TORCH_CPP_LOG_LEVEL": "FATAL",
        }
    )
)
hf_cache = modal.Volume.from_name("huggingface-cache", create_if_missing=True)  # 가중치를 볼륨에 캐시
vllm_cache = modal.Volume.from_name("vllm-cache", create_if_missing=True)  # torch.compile 캐시

with vllm_image.imports():
    import requests

app = modal.App("tax-labor-vllm")


def _auth_headers() -> dict[str, str]:
    """컨테이너 안에서 vLLM을 직접 부를 때 쓰는 API 키 헤더."""
    return {"Authorization": f"Bearer {os.environ['VLLM_API_KEY']}"}


def _check_running(process: subprocess.Popen) -> None:
    """vLLM 프로세스가 죽었으면 바로 실패시킨다 (헬스체크를 끝까지 기다리지 않게)."""
    if (code := process.poll()) is not None:
        raise subprocess.CalledProcessError(code, cmd=process.args)


def _wait_ready(process: subprocess.Popen, timeout_s: int = 15 * MINUTES) -> None:
    """vLLM /health 가 200을 돌려줄 때까지 기다린다."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        _check_running(process)
        try:
            requests.get(f"http://127.0.0.1:{VLLM_PORT}/health", timeout=5).raise_for_status()
            return
        except (requests.ConnectionError, requests.HTTPError, requests.Timeout):
            time.sleep(2)
    raise TimeoutError(f"vLLM이 {timeout_s}초 안에 준비되지 않았습니다")


def _warmup() -> None:
    """짧은 요청을 몇 번 보내 첫 요청에서만 생기는 초기화(커널 로드 등)를 스냅샷 전에 끝낸다."""
    payload = {
        "model": SERVED_MODEL_NAME,
        "messages": [{"role": "user", "content": "안녕하세요"}],
        "max_tokens": 16,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    for _ in range(3):
        requests.post(
            f"http://127.0.0.1:{VLLM_PORT}/v1/chat/completions", json=payload, headers=_auth_headers(), timeout=120
        ).raise_for_status()


@app.cls(
    image=vllm_image,
    gpu=GPU,
    scaledown_window=SCALEDOWN_MINUTES * MINUTES,
    timeout=30 * MINUTES,
    startup_timeout=20 * MINUTES,  # 스냅샷을 만드는 첫 부팅은 예전처럼 수 분 걸린다
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    secrets=[modal.Secret.from_name("tax-labor-vllm-key")],  # VLLM_API_KEY
    max_containers=1,  # 비용 보호: 동시에 켜지는 GPU 컨테이너를 1대로 제한
    enable_memory_snapshot=GPU_SNAPSHOT,
    experimental_options={"enable_gpu_snapshot": True} if GPU_SNAPSHOT else None,
)
@modal.concurrent(max_inputs=MAX_NUM_SEQS)
class VLLMServer:
    @modal.enter(snap=True)
    def start(self) -> None:
        """vLLM을 띄우고 워밍업한 뒤 재운다. 이 메서드가 끝난 상태가 스냅샷으로 저장된다."""
        cmd = [
            "vllm", "serve", MODEL_NAME,
            "--revision", MODEL_REVISION,
            "--served-model-name", SERVED_MODEL_NAME,
            "--host", "0.0.0.0", "--port", str(VLLM_PORT),
            "--api-key", os.environ["VLLM_API_KEY"],
            "--max-model-len", str(MAX_MODEL_LEN),
            "--max-num-seqs", str(MAX_NUM_SEQS),
            "--language-model-only",  # 이미지 인코더를 올리지 않아 KV 캐시 메모리를 확보
            # Qwen3.5 권장 설정 (vLLM recipes): 추론 분리 + 도구 호출
            "--reasoning-parser", "qwen3",
            "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder",
            "--enforce-eager" if FAST_BOOT else "--no-enforce-eager",
        ]
        if GPU_SNAPSHOT:
            cmd.append("--enable-sleep-mode")
        self.process = subprocess.Popen(cmd)
        _wait_ready(self.process)
        _warmup()
        if GPU_SNAPSHOT:
            # level 1: 가중치를 CPU 메모리로 내리고 KV 캐시를 비운다 → 스냅샷이 작아지고 복원 후 wake_up이 빠르다
            requests.post(
                f"http://127.0.0.1:{VLLM_PORT}/sleep?level=1", headers=_auth_headers(), timeout=5 * MINUTES
            ).raise_for_status()

    @modal.enter(snap=False)
    def wake(self) -> None:
        """스냅샷에서 복원된 뒤(또는 스냅샷 없이 막 켜진 뒤) 요청을 받을 수 있게 깨운다."""
        if GPU_SNAPSHOT:
            requests.post(
                f"http://127.0.0.1:{VLLM_PORT}/wake_up", headers=_auth_headers(), timeout=5 * MINUTES
            ).raise_for_status()
        _wait_ready(self.process, timeout_s=5 * MINUTES)

    # requires_proxy_auth: 프록시 인증 토큰 헤더가 없는 요청은 컨테이너(GPU)를 깨우기 전에 거부
    # vLLM은 enter 단계에서 이미 포트를 열었으므로 여기서는 할 일이 없다
    @modal.web_server(port=VLLM_PORT, startup_timeout=5 * MINUTES, requires_proxy_auth=True, label=URL_LABEL)
    def serve(self) -> None:
        pass

    @modal.exit()
    def stop(self) -> None:
        self.process.terminate()
