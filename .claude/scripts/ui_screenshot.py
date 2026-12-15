"""Streamlit 화면을 띄워 데스크톱·모바일 스크린샷을 찍는다.

디자인 에이전트가 수정 결과를 눈으로 확인하는 용도다.

사용법 (프로젝트 루트에서):
    uv run --with playwright python .claude/scripts/ui_screenshot.py
    uv run --with playwright python .claude/scripts/ui_screenshot.py --app ui/streamlit_app.py --port 8599

Chrome이 설치돼 있으면 그대로 쓰고, 없으면 처음 한 번 브라우저를 설치한다:
    uv run --with playwright playwright install chromium
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEWPORTS: dict[str, dict[str, int]] = {
    "desktop": {"width": 1440, "height": 900},
    "mobile": {"width": 390, "height": 844},
}


def wait_for_server(url: str, timeout_sec: float) -> bool:
    """서버가 응답할 때까지 기다린다. 시간 안에 뜨면 True를 돌려준다."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return True
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(0.5)
    return False


def capture(url: str, out_dir: Path, settle_ms: int) -> list[Path]:
    """뷰포트별로 전체 페이지 스크린샷을 찍고 저장한 경로 목록을 돌려준다."""
    saved: list[Path] = []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # noqa: BLE001 - 내장 Chromium이 없으면 설치된 Chrome으로 대체한다
            browser = p.chromium.launch(channel="chrome")
        for name, size in VIEWPORTS.items():
            page = browser.new_page(viewport=size, device_scale_factor=2)
            page.goto(url, wait_until="networkidle")
            # Streamlit은 첫 렌더 후에도 위젯을 늦게 그리므로 잠시 기다린다
            page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=20_000)
            page.wait_for_timeout(settle_ms)
            path = out_dir / f"ui_{name}.png"
            page.screenshot(path=str(path), full_page=True)
            saved.append(path)
            page.close()
        browser.close()
    return saved


def main() -> int:
    """Streamlit을 임시 포트로 띄우고 스크린샷을 찍은 뒤 서버를 종료한다."""
    parser = argparse.ArgumentParser(description="Streamlit UI 스크린샷")
    parser.add_argument("--app", default="ui/streamlit_app.py", help="Streamlit 앱 파일 경로")
    parser.add_argument("--port", type=int, default=8599, help="실사용 포트와 겹치지 않는 임시 포트")
    parser.add_argument("--out", default=".claude/screenshots", help="스크린샷 저장 폴더")
    parser.add_argument("--settle-ms", type=int, default=2500, help="렌더 후 대기 시간(ms)")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    url = f"http://localhost:{args.port}"

    # 파이프 대신 파일로 로그를 받는다 (파이프가 가득 차면 서버가 멈출 수 있다)
    log_path = out_dir / "streamlit.log"
    with log_path.open("w") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", args.app,
             "--server.port", str(args.port), "--server.headless", "true",
             "--browser.gatherUsageStats", "false"],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        if not wait_for_server(url, timeout_sec=30):
            print(f"Streamlit 서버가 30초 안에 뜨지 않았습니다. 로그: {log_path}", file=sys.stderr)
            return 1
        for path in capture(url, out_dir, args.settle_ms):
            print(path)
        return 0
    finally:
        # 이 스크립트가 띄운 서버만 종료한다
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    raise SystemExit(main())
