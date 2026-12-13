#!/bin/zsh
# 한 번에 실행: Ollama → API 서버 → UI. 사용법: ./start.sh  (끄기: Ctrl+C)
cd "$(dirname "$0")"
source "$HOME/.local/bin/env"

if ! curl -s localhost:11434 >/dev/null; then
  echo "Ollama 실행 중..."
  open -a Ollama
  until curl -s localhost:11434 >/dev/null; do sleep 1; done
fi

uv run uvicorn app.main:app --port 8000 &
API_PID=$!
trap "kill $API_PID 2>/dev/null" EXIT

until curl -s localhost:8000/health >/dev/null; do sleep 1; done
echo "API 준비 완료: http://localhost:8000/health"

(until curl -s localhost:8501 >/dev/null; do sleep 1; done; open http://localhost:8501) &
# headless: 첫 실행 때 이메일 입력 프롬프트에서 멈추지 않게 한다 (브라우저는 위에서 직접 연다)
uv run streamlit run ui/streamlit_app.py --server.port 8501 --server.headless true
