"""공개 데모 보호 장치: 가벼운 상태 확인(/health?deep=false), 하루·방문자별 질문 수 한도(app/quota.py)."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import main, quota
from app.config import settings


@pytest.fixture
def client() -> TestClient:
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def _fresh_store(monkeypatch: pytest.MonkeyPatch):
    """테스트마다 빈 메모리 저장소를 쓴다."""
    monkeypatch.setattr(quota, "_store", quota.MemoryStore())
    monkeypatch.setattr(settings, "demo_daily_limit", 0)
    monkeypatch.setattr(settings, "demo_ip_daily_limit", 0)


def test_health_shallow_does_not_call_llm(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """deep=false면 LLM 서버에 요청하지 않는다 (클라우드 GPU를 깨우지 않음)."""
    def _boom(*_a, **_k):
        raise AssertionError("LLM 서버를 호출하면 안 된다")

    monkeypatch.setattr(main.httpx, "get", _boom)
    r = client.get("/health", params={"deep": "false"})
    assert r.status_code == 200
    assert r.json()["llm_backend"] == settings.llm_backend


def test_limits_off_by_default() -> None:
    assert all(quota.take("1.2.3.4") is None for _ in range(500))
    assert quota._store.data == {}  # 한도가 없으면 아무것도 세지 않는다


def test_daily_limit_blocks_after_n(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "demo_daily_limit", 2)
    monkeypatch.setattr(main.agent, "answer", lambda *_a, **_k: {"answer": "ok"})
    assert client.post("/chat", json={"message": "a"}, headers={"X-Demo-Client": "1.1.1.1"}).status_code == 200
    assert client.post("/chat", json={"message": "b"}, headers={"X-Demo-Client": "2.2.2.2"}).status_code == 200
    r = client.post("/chat", json={"message": "c"}, headers={"X-Demo-Client": "3.3.3.3"})
    assert r.status_code == 429
    assert r.json()["error"] == quota.DAILY_LIMIT_MESSAGE


def test_per_client_limit_is_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "demo_ip_daily_limit", 2)
    assert quota.take("1.1.1.1") is None
    assert quota.take("1.1.1.1") is None
    assert quota.take("1.1.1.1") == quota.CLIENT_LIMIT_MESSAGE
    assert quota.take("9.9.9.9") is None  # 다른 방문자는 따로 센다


def test_counter_survives_new_process_via_shared_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """저장소가 공유되면(Modal Dict) 컨테이너가 새로 떠도 이어서 센다 — 메모리 카운터 우회 방지 (보안 감사 높음)."""
    monkeypatch.setattr(settings, "demo_daily_limit", 1)
    shared = quota.MemoryStore()
    monkeypatch.setattr(quota, "_store", shared)
    assert quota.take("a") is None
    monkeypatch.setattr(quota, "_store", shared)  # '새 컨테이너'가 같은 저장소를 본다
    assert quota.take("b") == quota.DAILY_LIMIT_MESSAGE


def test_ip_is_hashed_not_stored_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "demo_ip_daily_limit", 5)
    quota.take("203.0.113.7")
    assert not any("203.0.113.7" in k for k in quota._store.data)


def test_store_error_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def get(self, *_a, **_k):
            raise RuntimeError("down")

        def put(self, *_a, **_k):
            raise RuntimeError("down")

    monkeypatch.setattr(settings, "demo_daily_limit", 10)
    monkeypatch.setattr(quota, "_store", Broken())
    assert quota.take("x") == quota.STORE_ERROR_MESSAGE


def test_day_key_uses_korea_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "demo_daily_limit", 5)
    quota.take("x")
    today_kst = datetime.now(quota.KST).strftime("%Y-%m-%d")
    assert f"{today_kst}:all" in quota._store.data
