"""공개 데모 모드: 세션 헤더, 세션 분리, 상한·TTL, 시드 복사본, DB 파일 미생성 (명세 2026-12-17 "데모 모드")."""
import sqlite3
import sys

import pytest

from app.config import settings
from app.store import reset_stores
from app.store.memory_store import DemoBusyError, DemoRateError, DemoSessions, MemoryStore
from app.store.seed import seed_store
from tests.conftest import employee_body

A = "session-aaaaaaaaaaaa"
B = "session-bbbbbbbbbbbb"


@pytest.fixture
def demo(erp_client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    reset_stores()
    return erp_client


def _h(sid: str) -> dict:
    return {"X-Demo-Session": sid}


@pytest.mark.parametrize("headers", [{}, _h("short"), _h("a" * 65), _h("bad session id!!!!")])
def test_session_header_required(demo, headers):
    r = demo.get("/employees", headers=headers)
    assert r.status_code == 400 and r.json() == {"error": "세션 정보가 없습니다. 페이지를 새로고침해 주세요."}


def test_new_session_gets_seed(demo):
    body = demo.get("/employees", headers=_h(A)).json()
    assert body["count"] == 4
    assert all(e["name"].startswith("샘플 ") for e in body["employees"])
    business = demo.get("/business", headers=_h(A)).json()
    assert business["configured"] is True and business["name"] == "샘플 다온분식"


def test_seed_hourly_wage_meets_minimum():
    from app.tools.rates import CURRENT

    s = MemoryStore()
    seed_store(s)
    hourly = [e for e in s.list_employees() if e["wage_type"] == "hourly"]
    assert hourly and all(e["wage_amount"] >= CURRENT.minimum_hourly_wage for e in hourly)


def test_sessions_are_isolated(demo):
    demo.post("/employees", json=employee_body(name="A의 직원"), headers=_h(A))
    # 시드 직원에게 확정 급여·계약서가 있어 force로 지운다 (보존 의무 확인 뒤 삭제)
    assert demo.delete("/employees/1", headers=_h(A)).status_code == 409
    demo.delete("/employees/1?force=true", headers=_h(A))
    demo.put("/employees/2", json=employee_body(name="A가 고침"), headers=_h(A))
    names_b = [e["name"] for e in demo.get("/employees", headers=_h(B)).json()["employees"]]
    assert names_b == ["샘플 김하늘", "샘플 이보람", "샘플 박서준", "샘플 최다은"]
    names_a = [e["name"] for e in demo.get("/employees", headers=_h(A)).json()["employees"]]
    assert "A의 직원" in names_a and "샘플 김하늘" not in names_a and "A가 고침" in names_a


def test_local_mode_ignores_header(erp_client):
    r = erp_client.get("/employees", headers=_h("short"))
    assert r.status_code == 200 and r.json()["count"] == 0


def test_demo_employee_limit(demo):
    for i in range(6):
        assert demo.post("/employees", json=employee_body(name=f"추가{i}"), headers=_h(A)).status_code == 201
    r = demo.post("/employees", json=employee_body(name="열한번째"), headers=_h(A))
    assert r.status_code == 400 and "10명" in r.json()["error"]


def test_session_cap_evicts_least_recent():
    now = [0.0]
    sessions = DemoSessions(max_sessions=3, ttl_s=3600, max_employees=10, seed=seed_store, clock=lambda: now[0])
    s1, _ = sessions.get("s1")
    sessions.get("s2")
    sessions.get("s3")
    sessions.get("s1")  # s1을 최근으로
    sessions.get("s4")  # 가장 오래 안 쓴 s2가 폐기
    assert len(sessions) == 3
    assert sessions.get("s1")[0] is s1
    assert len(sessions) == 3


def test_session_ttl_restarts_with_fresh_seed():
    now = [0.0]
    sessions = DemoSessions(max_sessions=3, ttl_s=60, max_employees=10, seed=seed_store, clock=lambda: now[0])
    s, _ = sessions.get("s1")
    s.delete_employee(1, force=True)
    now[0] = 61
    fresh, created = sessions.get("s1")
    assert created
    assert fresh is not s and len(fresh.list_employees()) == 4


def test_seed_is_a_copy():
    first, second = MemoryStore(), MemoryStore()
    seed_store(first)
    emp = first.get_employee(1)
    first.update_employee(1, {**emp, "name": "바뀐 이름", "work_days": ["월"]}, "now")
    seed_store(second)
    assert second.get_employee(1)["name"] == "샘플 김하늘"
    assert second.get_employee(1)["work_days"] == ["월", "화", "수", "목", "금"]


def test_demo_never_touches_sqlite(demo, monkeypatch, tmp_path):
    """모든 엔드포인트를 불러도 DB 파일이 생기지 않고 sqlite3.connect도 불리지 않는다."""
    sys.modules.pop("app.store.sqlite_store", None)

    def no_connect(*_a, **_kw):
        raise AssertionError("데모 모드에서 sqlite3.connect를 불렀습니다")

    monkeypatch.setattr(sqlite3, "connect", no_connect)
    h = _h(A)
    assert demo.get("/business", headers=h).status_code == 200
    assert demo.put("/business", json={"name": "데모", "employee_count": 3, "tax_type": "general"}, headers=h).status_code == 200
    assert demo.post("/employees", json=employee_body(), headers=h).status_code == 201
    assert demo.get("/employees/5", headers=h).status_code == 200
    assert demo.put("/employees/5", json=employee_body(), headers=h).status_code == 200
    assert demo.post("/payroll/2026-04/calculate", headers=h).status_code == 200
    assert demo.post("/payroll/2026-04/finalize", json={"confirm": True}, headers=h).status_code == 200
    assert demo.get("/payroll/2026-04", headers=h).status_code == 200
    assert demo.post("/employees/1/contracts", headers=h).status_code in (200, 201)
    assert demo.get("/contracts", headers=h).status_code == 200
    assert demo.delete("/employees/2?force=true", headers=h).status_code == 204
    assert demo.delete("/employees/1?force=true", headers=h).status_code == 204
    db = tmp_path / "store" / "business.db"
    assert not db.exists() and not db.with_name("business.db-journal").exists()
    assert "app.store.sqlite_store" not in sys.modules


def test_session_id_with_trailing_newline_rejected(demo):
    assert demo.get("/employees", headers={"X-Demo-Session": "a" * 16 + "\n"}).status_code == 400


def test_recent_sessions_are_not_evicted():
    now = [0.0]
    sessions = DemoSessions(max_sessions=2, ttl_s=3600, max_employees=10, seed=seed_store, clock=lambda: now[0], min_idle_s=600)
    sessions.get("s1")
    sessions.get("s2")
    now[0] = 599
    with pytest.raises(DemoBusyError):
        sessions.get("s3")
    assert sessions.get("s1")[1] is False and len(sessions) == 2  # 기존 방문자는 그대로
    now[0] = 1200  # s2는 1200초 동안 안 씀 → 밀어낼 수 있음
    _store, created = sessions.get("s3")
    assert created and len(sessions) == 2


def test_new_sessions_per_client_limited():
    now = [0.0]
    sessions = DemoSessions(max_sessions=50, ttl_s=3600, max_employees=10, clock=lambda: now[0], new_per_client_hour=2)
    sessions.get("a1", "1.2.3.4")
    sessions.get("a2", "1.2.3.4")
    with pytest.raises(DemoRateError):
        sessions.get("a3", "1.2.3.4")
    assert sessions.get("a1", "1.2.3.4")[1] is False  # 이미 있는 세션은 제한 없음
    sessions.get("b1", "5.6.7.8")  # 다른 방문자는 별도
    sessions.get("c1")
    sessions.get("c2")
    with pytest.raises(DemoRateError):
        sessions.get("c3")  # 방문자 정보가 없으면 공용 칸 하나로 센다
    now[0] = 3601
    assert sessions.get("a3", "1.2.3.4")[1] is True


def test_api_busy_and_rate_codes(demo, monkeypatch):
    monkeypatch.setattr(settings, "demo_new_sessions_per_ip_hour", 1)
    reset_stores()
    h = {"X-Demo-Session": A, "X-Demo-Client": "9.9.9.9"}
    r = demo.get("/employees", headers=h)
    assert r.status_code == 200 and r.headers.get("X-Demo-Session-New") == "1"
    r = demo.get("/employees", headers=h)
    assert r.status_code == 200 and "X-Demo-Session-New" not in r.headers
    r = demo.get("/employees", headers={"X-Demo-Session": B, "X-Demo-Client": "9.9.9.9"})
    assert r.status_code == 429 and "너무 많이" in r.json()["error"]
    monkeypatch.setattr(settings, "demo_new_sessions_per_ip_hour", 100)
    monkeypatch.setattr(settings, "demo_max_sessions", 1)
    reset_stores()
    demo.get("/employees", headers={"X-Demo-Session": A})
    r = demo.get("/employees", headers={"X-Demo-Session": B})
    assert r.status_code == 503 and "붐비고" in r.json()["error"]


def test_health_flags(erp_client, monkeypatch):
    body = erp_client.get("/health", params={"deep": False}).json()
    assert body["demo_mode"] is False and body["employee_context"] is (settings.llm_backend != "vllm")
    assert body["demo_session_ttl_s"] == settings.demo_session_ttl_s
    monkeypatch.setattr(settings, "demo_mode", True)
    body = erp_client.get("/health", params={"deep": False}).json()
    assert body["demo_mode"] is True and body["employee_context"] is False
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "llm_backend", "vllm")
    assert erp_client.get("/health", params={"deep": False}).json()["employee_context"] is False


def test_seed_has_finalized_history_and_one_contract():
    from datetime import datetime

    from app.store import KST, seed
    from app.store.seed import history_months

    today = datetime(2026, 12, 22, tzinfo=KST)  # 실행일과 무관하게 고정
    s = MemoryStore()
    s.put_business(seed.seed_business(), seed.now_kst())
    for employee in seed.seed_employees():
        s.add_employee(employee, seed.now_kst())
    seed.seed_history(s, today)
    months = history_months(today)
    assert months == ["2026-09", "2026-10", "2026-11"]
    assert all(s.month_status(ym) == "finalized" and s.get_payroll(ym) for ym in months)
    names = {e["id"]: e["name"] for e in s.list_employees()}
    assert [names[c["employee_id"]] for c in s.list_contracts()] == ["샘플 김하늘"]
    # 샘플 입사월(2026-03)보다 앞선 달은 넣지 않는다
    assert history_months(datetime(2026, 4, 15, tzinfo=KST)) == ["2026-03"]
    assert history_months(datetime(2027, 1, 5, tzinfo=KST)) == ["2026-10", "2026-11", "2026-12"]
    # 급여 계산이 지원하지 않는 2027년 이후 달은 넣지 않는다
    assert history_months(datetime(2027, 3, 5, tzinfo=KST)) == ["2026-12"]
    assert history_months(datetime(2027, 6, 5, tzinfo=KST)) == []


def test_seed_history_failure_still_opens_session(monkeypatch):
    from app.store import seed

    def boom(store, today=None):
        raise RuntimeError("x")

    monkeypatch.setattr(seed, "seed_history", boom)
    s = MemoryStore()
    seed.seed_store(s)
    assert len(s.list_employees()) == 4 and not s.list_contracts()
