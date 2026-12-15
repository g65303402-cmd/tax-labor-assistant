"""Modal(서버리스 GPU)에 vLLM으로 Qwen3.5-9B를 띄운다. OpenAI 호환 API라 앱 코드는 설정만 바꾸면 된다.

준비 (한 번)
  uv run modal setup                                   # 브라우저로 Modal 계정 연결
  uv run modal secret create tax-labor-vllm-key VLLM_API_KEY=<임의의 긴 문자열>
배포
  uv run modal deploy deploy/modal_vllm.py             # 출력되는 https://...modal.run 주소를 기록
앱에서 쓰기 (.env)
  LLM_BACKEND=vllm
  LLM_BASE_URL=https://<위 주소>/v1
  LLM_MODEL=tax-qwen3.5-9b
  LLM_API_KEY=<위 VLLM_API_KEY와 같은 값>
프록시 인증 토큰 (필수: 없으면 요청이 컨테이너 앞 Modal 프록시에서 거부된다)
  Modal 대시보드 → Settings → Proxy Auth Tokens 에서 토큰을 만든다.
  .env.modal 에 MODAL_PROXY_KEY=<토큰 ID>, MODAL_PROXY_SECRET=<토큰 시크릿> 으로 넣는다.
  앱은 이 값을 Modal-Key / Modal-Secret 헤더로 보낸다 (VLLM_API_KEY 인증과 별개로 이중 방어).

비용·보안
- 요청이 없으면 SCALEDOWN_MINUTES 뒤 컨테이너가 꺼져 GPU 과금이 멈춘다 (다음 요청은 콜드 스타트로 수십 초~수 분).
- requires_proxy_auth=True: Modal-Key/Modal-Secret 헤더가 없는 요청은 Modal 프록시가 앞단에서 거부해 GPU가 깨어나지 않는다.
- max_containers=1: 동시에 켜지는 GPU를 1대로 제한해 비용 폭주를 막는다.
- 주소는 인터넷에 공개되므로 API 키 없이 부르면 vLLM이 401로 거부한다. Modal 공식 예제는 인증 없이 열어 두니 그대로 쓰지 말 것.
- 질문 내용이 본인 Modal 계정의 GPU 컨테이너로 간다. 실제 급여·인사 데이터는 로컬(Ollama) 모드로 쓸 것.
"""
import os
import subprocess

import modal

MODEL_NAME = "Qwen/Qwen3.5-9B"  # Apache-2.0, 9.65B 파라미터, bf16 약 19GB
MODEL_REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"  # 재현성을 위해 커밋 고정
SERVED_MODEL_NAME = "tax-qwen3.5-9b"
GPU = "L40S"  # 48GB: bf16 가중치 19GB + KV 캐시. 24GB GPU(L4·A10G)는 여유가 없다
MAX_MODEL_LEN = 8192  # 로컬 ollama/Modelfile과 같은 컨텍스트
SCALEDOWN_MINUTES = 5
FAST_BOOT = False  # True: --enforce-eager(CUDA graph 끔) → 콜드 스타트↓, 생성 속도↓. 실측 비교는 README 참고
VLLM_PORT = 8000
MINUTES = 60

vllm_image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    # Modal 공식 vLLM 예제(2026)와 같은 버전. Qwen3.5 파서가 안 맞으면 여기부터 올린다
    .uv_pip_install("vllm==0.21.0", "transformers==5.8.1")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})
)
hf_cache = modal.Volume.from_name("huggingface-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("vllm-cache", create_if_missing=True)

app = modal.App("tax-labor-vllm")


@app.function(
    image=vllm_image,
    gpu=GPU,
    scaledown_window=SCALEDOWN_MINUTES * MINUTES,
    timeout=30 * MINUTES,
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    secrets=[modal.Secret.from_name("tax-labor-vllm-key")],  # VLLM_API_KEY
    max_containers=1,  # 비용 보호: 동시에 켜지는 GPU 컨테이너를 1대로 제한
)
@modal.concurrent(max_inputs=16)
# requires_proxy_auth: 프록시 인증 토큰 헤더가 없는 요청은 컨테이너(GPU)를 깨우기 전에 거부
@modal.web_server(port=VLLM_PORT, startup_timeout=15 * MINUTES, requires_proxy_auth=True)
def serve():
    cmd = [
        "vllm", "serve", MODEL_NAME,
        "--revision", MODEL_REVISION,
        "--served-model-name", SERVED_MODEL_NAME,
        "--host", "0.0.0.0", "--port", str(VLLM_PORT),
        "--api-key", os.environ["VLLM_API_KEY"],
        "--max-model-len", str(MAX_MODEL_LEN),
        "--language-model-only",  # 이미지 인코더를 올리지 않아 KV 캐시 메모리를 확보
        # Qwen3.5 권장 설정 (vLLM recipes): 추론 분리 + 도구 호출
        "--reasoning-parser", "qwen3",
        "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder",
        "--enforce-eager" if FAST_BOOT else "--no-enforce-eager",
    ]
    subprocess.Popen(cmd)
