"""실제 앱(Streamlit + FastAPI + 로컬 LLM)을 브라우저로 조작해 README용 데모 GIF와 스크린샷을 만든다.

준비: API와 UI를 띄운다 (./start.sh 또는 uvicorn + streamlit), 그리고 `uv run playwright install chromium` (최초 1회)
실행: uv run python scripts/record_demo.py
결과: docs/images/demo.gif, docs/images/demo-<번호>.png

손으로 녹화하지 않으므로 기능이 바뀌면 같은 명령으로 다시 만들 수 있다. 답변은 실제 모델이 그때그때 생성한다.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

UI_URL = "http://127.0.0.1:8501"  # 서버는 127.0.0.1에만 열린다 (보안 보강)
OUT = Path(__file__).resolve().parent.parent / "docs" / "images"
VIEWPORT = {"width": 1100, "height": 1250}
GIF_WIDTH = 820
QUESTIONS = [
    "주 20시간 일하는 알바 시급 10,320원이면 주휴수당이 얼마예요? 결근은 없어요.",
    (
        "근로계약서 만들어줘. 행복카페(서울 마포구 합정동), 직원 이민수, 홀 서빙, 2027-01-04부터, "
        "토일 10:00~18:00 휴게 1시간, 시급 10,500원, 월급날 매달 10일, 직원은 이 친구까지 3명."
    ),
    "직원 4명인 가게인데 연차 줘야 하나요?",
]
SPINNER_TEXT = "계산하고 법령을 찾는 중"


def shot(page) -> Image.Image:
    return Image.open(io.BytesIO(page.screenshot())).convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frames: list[tuple[Image.Image, int]] = []  # (화면, 보여줄 시간 ms)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1, locale="ko-KR")
        page.goto(UI_URL)
        chat = page.get_by_test_id("stChatInputTextArea")
        chat.wait_for(timeout=60_000)
        frames.append((shot(page), 1500))

        for i, q in enumerate(QUESTIONS, start=1):
            chat.click()
            # 질문을 몇 덩어리로 나눠 입력해 타이핑하는 느낌을 준다
            step = max(1, len(q) // 4)
            for k in range(step, len(q) + step, step):
                chat.fill(q[:k])
                frames.append((shot(page), 250))
            frames.append((shot(page), 700))
            chat.press("Enter")

            started = time.time()
            page.get_by_text(SPINNER_TEXT).first.wait_for(timeout=15_000)
            frames.append((shot(page), 1200))  # 생각하는 중 (실제 대기 시간은 GIF에서 줄인다)
            page.get_by_text(SPINNER_TEXT).first.wait_for(state="detached", timeout=180_000)
            elapsed = time.time() - started
            page.wait_for_timeout(800)  # 마지막 렌더링
            page.mouse.wheel(0, 20_000)  # 새 답변이 보이도록 아래로
            page.wait_for_timeout(500)
            answer = shot(page)
            answer.save(OUT / f"demo-{i}.png")
            frames.append((answer, 4500))
            print(f"[{i}] 응답 {elapsed:.1f}초 → {OUT / f'demo-{i}.png'}")
        browser.close()

    # GIF: 크기를 줄이고 같은 팔레트로 맞춰 용량을 줄인다
    scaled = [
        (img.resize((GIF_WIDTH, round(img.height * GIF_WIDTH / img.width)), Image.LANCZOS), ms) for img, ms in frames
    ]
    images = [img.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for img, _ in scaled]
    gif = OUT / "demo.gif"
    images[0].save(gif, save_all=True, append_images=images[1:], duration=[ms for _, ms in scaled], loop=0, optimize=True)
    print(f"GIF: {gif} ({gif.stat().st_size / 1e6:.1f}MB, {len(images)}프레임)")


if __name__ == "__main__":
    main()
