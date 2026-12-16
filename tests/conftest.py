"""테스트 공통 설정.

테스트가 가짜 대화로 에이전트를 부를 때 Langfuse에 기록이 쌓이지 않게 관측을 끈다.
(.env에 Langfuse 키가 있으면 테스트 실행마다 가짜 trace가 저장되던 문제)
환경변수는 .env보다 우선하므로 app 모듈을 불러오기 전에 비워 둔다.
"""
import os

os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""

import pytest

from app.config import settings
from app.store import reset_stores


@pytest.fixture(autouse=True)
def _isolated_business_store(tmp_path, monkeypatch):
    """직원 저장소를 테스트마다 tmp_path로 돌리고, TestClient의 Host(testserver)를 허용한다. 실제 storage/는 건드리지 않는다."""
    monkeypatch.setattr(settings, "business_db_path", str(tmp_path / "store" / "business.db"))
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "allowed_hosts", [*settings.allowed_hosts, "testserver"])
    reset_stores()
    yield
    reset_stores()


def employee_body(**overrides) -> dict:
    """직원 등록 기본 본문 (월급 직원, 계약서 필수값 모두 있음)."""
    body = {
        "name": "테스트홍길동", "employment_type": "employee", "hire_date": "2026-03-02",
        "wage_type": "monthly", "wage_amount": 2_800_000,
        "work_days": ["월", "화", "수", "목", "금"], "start_time": "09:00", "end_time": "18:00", "break_minutes": 60,
        "workplace": "서울 샘플구 예시로 1", "job_description": "주방 보조", "pay_day": 10,
        "dependents": 3, "children": 1, "nontaxable": 200_000,
    }
    body.update(overrides)
    return {k: v for k, v in body.items() if v is not ...}


BUSINESS_BODY = {
    "name": "테스트상회", "address": "서울 샘플구 예시로 9", "employee_count": 3,
    "tax_type": "general", "industry": None, "company_size": "under_150",
}


@pytest.fixture
def erp_client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)
