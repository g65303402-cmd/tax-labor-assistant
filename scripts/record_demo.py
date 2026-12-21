"""실제 앱(Streamlit ERP 화면 + FastAPI + 로컬 LLM)을 브라우저로 조작해 README용 데모 GIF와 스크린샷을 만든다.

이야기 순서: 대시보드 → 직원 관리 → 급여대장(이번 달 계산, 확정은 하지 않음) → AI 상담(등록 직원 정보 사용)
→ 세무 일정 → 대시보드(이번 달 인건비가 채워짐)
결과: docs/images/demo.gif (폭 820px), docs/images/demo-1.png … demo-4.png (1440px 데스크톱 화면)
  demo-1 대시보드 · demo-2 급여대장 · demo-3 AI 상담(등록 정보 사용 배지) · demo-4 세무 일정

실제 장부(storage/business.db)를 쓰지 않도록, 임시 DB와 다른 포트로 서버를 따로 띄워서 녹화한다.
(평소 쓰는 8000·8501 앱은 그대로 둔다. Ollama가 켜져 있어야 AI 상담 답변이 실제로 생성된다.)

    D=$(mktemp -d)   # 빈 임시 폴더
    BUSINESS_DB_PATH=$D/business.db LANGFUSE_RECORD_TEXT=false \\
        uv run uvicorn app.main:app --host 127.0.0.1 --port 8040 &
    API_URL=http://127.0.0.1:8040 uv run streamlit run ui/streamlit_app.py \\
        --server.address 127.0.0.1 --server.port 8541 --server.headless true &
    uv run playwright install chromium     # 최초 1회
    uv run python scripts/record_demo.py --ui http://127.0.0.1:8541 --seed-api http://127.0.0.1:8040
    # 끝나면 두 서버를 끄고 rm -rf $D

--seed-api를 주면 그 API에 가상의 샘플 데이터(사업장 '샘플카페', 직원 김샘플·이예시·박알바·최프리,
11월 급여 확정, 김샘플 계약서 1건)를 넣는다. 직원이 이미 있는 DB에는 넣지 않고 멈춘다 (실제 장부 보호).
UI 주소는 --ui 또는 환경변수 DEMO_UI_URL (기본 http://127.0.0.1:8501).

손으로 녹화하지 않으므로 화면이 바뀌면 같은 명령으로 다시 만들 수 있다. 답변은 실제 모델이 그때그때 생성한다.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
from pathlib import Path

import httpx
from PIL import Image
from playwright.sync_api import Page, sync_playwright

OUT = Path(__file__).resolve().parent.parent / "docs" / "images"
GIF_VIEWPORT = {"width": 1280, "height": 800}  # GIF용 (820px로 줄여도 글자가 읽히는 크기)
STILL_VIEWPORT = {"width": 1440, "height": 1000}  # README 스크린샷용
GIF_WIDTH = 820
PAY_MONTH = "2026-12"  # 급여대장에서 계산해 보일 달 (확정하지 않는다)
QUESTION = "이예시 실수령액 얼마야?"  # 9B 모델이 "김샘플"은 "김샘실"로 잘못 옮겨 적는 경우가 있어 이 이름을 쓴다
SPINNER_TEXT = "계산하고 법령을 찾는 중"
BADGE_TEXT = "등록 정보 사용"

# 가상의 샘플 데이터. 실제 사람·가게와 무관한 이름이며 주민번호·계좌는 없다
BUSINESS = {"name": "샘플카페", "address": "서울 샘플구 예시로 1", "employee_count": 4,
            "tax_type": "general", "company_size": "under_150"}
WEEKDAYS = ["월", "화", "수", "목", "금"]
EMPLOYEES = [
    {"name": "김샘플", "employment_type": "employee", "hire_date": "2026-03-02", "wage_type": "monthly",
     "wage_amount": 2_800_000, "work_days": WEEKDAYS, "start_time": "09:00", "end_time": "18:00",
     "break_minutes": 60, "job_description": "매장 관리", "pay_day": 10, "dependents": 3, "children": 1,
     "nontaxable": 200_000},
    {"name": "이예시", "employment_type": "employee", "hire_date": "2026-05-11", "wage_type": "monthly",
     "wage_amount": 2_400_000, "work_days": WEEKDAYS, "start_time": "10:00", "end_time": "19:00",
     "break_minutes": 60, "job_description": "바리스타", "pay_day": 10, "nontaxable": 200_000},
    {"name": "박알바", "employment_type": "part_time", "hire_date": "2026-07-01", "wage_type": "hourly",
     "wage_amount": 10_500, "work_days": ["토", "일"], "start_time": "10:00", "end_time": "18:00",
     "break_minutes": 60, "job_description": "홀 서빙", "pay_day": 10},
    {"name": "최프리", "employment_type": "freelancer", "hire_date": "2026-09-01", "wage_type": "monthly",
     "wage_amount": 1_500_000, "job_description": "메뉴 디자인"},
]
FINALIZED_MONTH = "2026-11"  # 지난달은 확정해 둔다 (이력이 있는 장부처럼 보이게)


def seed(api_url: str) -> None:
    """빈 DB에 샘플 데이터를 API로 넣는다. 직원이 이미 있으면 실제 장부일 수 있으므로 멈춘다."""
    with httpx.Client(base_url=api_url, timeout=60) as c:
        existing = c.get("/employees").raise_for_status().json().get("employees", [])
        if existing:
            sys.exit(f"{api_url}에 직원이 이미 {len(existing)}명 있습니다. 빈 임시 DB로 띄운 API에만 --seed-api를 쓰세요.")
        c.put("/business", json=BUSINESS).raise_for_status()
        ids = [c.post("/employees", json=e).raise_for_status().json()["id"] for e in EMPLOYEES]
        c.post(f"/payroll/{FINALIZED_MONTH}/calculate").raise_for_status()
        c.post(f"/payroll/{FINALIZED_MONTH}/finalize", json={"confirm": True}).raise_for_status()
        c.post(f"/employees/{ids[0]}/contracts").raise_for_status()
    print(f"샘플 데이터 입력: 사업장 1, 직원 {len(ids)}명, {FINALIZED_MONTH} 급여 확정, 계약서 1건")


class Recorder:
    """GIF 프레임(화면, 보여 줄 ms)과 1440px 스크린샷을 모은다."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.frames: list[tuple[Image.Image, int]] = []

    def frame(self, ms: int) -> None:
        self.frames.append((Image.open(io.BytesIO(self.page.screenshot())).convert("RGB"), ms))

    def still(self, name: str) -> None:
        """넓은 화면으로 잠깐 바꿔 찍고 GIF 크기로 되돌린다."""
        self.page.set_viewport_size(STILL_VIEWPORT)
        self.page.wait_for_timeout(1200)
        self.page.screenshot(path=OUT / name)
        self.page.set_viewport_size(GIF_VIEWPORT)
        self.page.wait_for_timeout(1000)
        print(f"스크린샷 → {OUT / name}")


def settle(page: Page, ms: int = 600) -> None:
    """Streamlit이 다시 그리기를 마칠 때까지 기다린다 (실행 중 표시가 사라진 뒤 조금 더)."""
    page.wait_for_timeout(300)
    page.locator('[data-testid="stStatusWidget"]').wait_for(state="detached", timeout=60_000)
    page.wait_for_timeout(ms)


def go(page: Page, menu: str) -> None:
    """사이드바 메뉴를 눌러 페이지를 옮긴다 (세션이 유지된다)."""
    page.get_by_test_id("stSidebarNav").get_by_role("link", name=menu).click()
    page.mouse.move(GIF_VIEWPORT["width"] - 10, GIF_VIEWPORT["height"] - 10)  # 사이드바 접기 버튼·표 도구 막대가 안 보이게
    settle(page, 1200)


def wait_toast_gone(page: Page) -> None:
    """'급여를 계산했습니다' 토스트가 사라질 때까지 기다린다 (스크린샷을 가리지 않게)."""
    toast = page.get_by_test_id("stToast")
    if toast.count():
        toast.first.wait_for(state="detached", timeout=15_000)


def scroll_main(page: Page, dy: int) -> None:
    page.mouse.move(GIF_VIEWPORT["width"] - 10, GIF_VIEWPORT["height"] - 10)  # 본문 위 빈 곳에서 굴린다
    page.mouse.wheel(0, dy)
    page.wait_for_timeout(500)


def record(ui_url: str) -> list[tuple[Image.Image, int]]:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport=GIF_VIEWPORT, device_scale_factor=1, locale="ko-KR")
        rec = Recorder(page)

        # 1. 대시보드: 숫자 카드 + 다가오는 세무 기한
        page.goto(ui_url)
        page.get_by_text("다가오는 세무 기한").wait_for(timeout=60_000)
        page.get_by_text("D-", exact=False).first.wait_for(timeout=60_000)
        settle(page, 1000)
        rec.frame(3500)
        rec.still("demo-1.png")

        # 2. 직원 관리: 샘플 직원 목록
        go(page, "직원 관리")
        page.get_by_test_id("stDataFrame").first.wait_for(timeout=30_000)
        settle(page, 800)
        rec.frame(3000)

        # 3. 급여대장: 이번 달 계산 → 합계 카드 + 표 (확정은 하지 않는다)
        go(page, "급여대장")
        button = page.get_by_role("button", name="급여 계산")
        button.wait_for(timeout=30_000)
        rec.frame(1800)
        button.click()
        page.get_by_text("실수령 합계").first.wait_for(timeout=60_000)
        settle(page, 1000)
        rec.frame(1500)  # 계산 직후 (토스트 포함)
        scroll_main(page, 320)
        rec.frame(4000)
        wait_toast_gone(page)
        scroll_main(page, -2000)
        rec.still("demo-2.png")

        # 4. AI 상담: 등록 직원 이름으로 물어보면 등록 정보를 계산에 쓴다
        go(page, "AI 상담")
        chat = page.get_by_test_id("stChatInputTextArea")
        chat.wait_for(timeout=30_000)
        scroll_main(page, -2000)  # 앞 페이지의 스크롤 위치가 남아 있으면 맨 위로
        toggle = page.get_by_role("checkbox", name="등록 직원 정보 사용")
        if toggle.count() and not toggle.is_checked():
            toggle.check(force=True)
            settle(page)
        rec.frame(1500)
        chat.click()
        step = max(1, len(QUESTION) // 4)  # 몇 덩어리로 나눠 입력해 타이핑하는 느낌을 준다
        for k in range(step, len(QUESTION) + step, step):
            chat.fill(QUESTION[:k])
            rec.frame(250)
        rec.frame(700)
        chat.press("Enter")
        started = time.time()
        page.get_by_text(SPINNER_TEXT).first.wait_for(timeout=15_000)
        rec.frame(1500)  # 생각하는 중 (실제 대기 시간은 GIF에서 줄인다)
        page.get_by_text(SPINNER_TEXT).first.wait_for(state="detached", timeout=180_000)
        print(f"AI 응답 {time.time() - started:.1f}초")
        settle(page, 800)
        badge = page.get_by_text(BADGE_TEXT)
        if badge.count():
            # 질문과 배지가 화면 위쪽에 오게 맞춘다
            page.get_by_test_id("stChatMessage").first.evaluate("el => el.scrollIntoView({block: 'start'})")
            page.wait_for_timeout(500)
        else:
            print("경고: '등록 정보 사용' 배지가 보이지 않습니다 (서버 응답에 employee_context_used가 없음).")
            scroll_main(page, 20_000)
        rec.frame(6000)
        rec.still("demo-3.png")

        # 5. 세무 일정: D-day 목록
        go(page, "세무 일정")
        page.get_by_text("D-", exact=False).first.wait_for(timeout=60_000)
        settle(page, 800)
        rec.frame(1500)
        scroll_main(page, 420)
        rec.frame(3500)
        scroll_main(page, -2000)
        rec.still("demo-4.png")

        # 6. 대시보드로 돌아오면 이번 달 인건비·미확정 급여가 바뀌어 있다
        go(page, "대시보드")
        page.get_by_text("다가오는 세무 기한").wait_for(timeout=60_000)
        settle(page, 1000)
        rec.frame(3500)

        browser.close()
    return rec.frames


def save_gif(frames: list[tuple[Image.Image, int]]) -> None:
    """크기를 줄이고 같은 팔레트로 맞춰 용량을 줄인다."""
    scaled = [
        (img.resize((GIF_WIDTH, round(img.height * GIF_WIDTH / img.width)), Image.LANCZOS), ms) for img, ms in frames
    ]
    images = [img.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for img, _ in scaled]
    gif = OUT / "demo.gif"
    durations = [ms for _, ms in scaled]
    images[0].save(gif, save_all=True, append_images=images[1:], duration=durations, loop=0, optimize=True)
    print(f"GIF: {gif} ({gif.stat().st_size / 1e6:.1f}MB, {len(images)}프레임, {sum(durations) / 1000:.0f}초)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ui", default=os.getenv("DEMO_UI_URL", "http://127.0.0.1:8501"), help="Streamlit 주소")
    parser.add_argument("--seed-api", help="빈 임시 DB로 띄운 API 주소. 주면 샘플 데이터를 먼저 넣는다")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    if args.seed_api:
        seed(args.seed_api.rstrip("/"))
    save_gif(record(args.ui.rstrip("/")))


if __name__ == "__main__":
    main()
