"""직원·사업장 API: CRUD, 입력 검증 경계값, 상한, Host 검사 (명세 2026-12-17 "입력 검증")."""
import pytest

from app.config import settings
from tests.conftest import BUSINESS_BODY, employee_body


def test_business_get_put(erp_client):
    assert erp_client.get("/business").json() == {"configured": False}
    r = erp_client.put("/business", json=BUSINESS_BODY)
    assert r.status_code == 200
    assert r.json()["configured"] is True and r.json()["name"] == "테스트상회"
    assert erp_client.get("/business").json()["employee_count"] == 3
    assert erp_client.put("/business", json={**BUSINESS_BODY, "employee_count": -1}).status_code == 422
    assert erp_client.put("/business", json={**BUSINESS_BODY, "tax_type": "x"}).status_code == 422
    assert erp_client.put("/business", json={**BUSINESS_BODY, "industry": "retail_food", "tax_type": "simplified"}).status_code == 200


def test_employee_crud(erp_client):
    r = erp_client.post("/employees", json=employee_body())
    assert r.status_code == 201
    e = r.json()
    assert e["id"] == 1 and e["weekly_hours"] == 40.0 and e["termination_date"] is None and e["social_insurance"] is True
    assert erp_client.get("/employees").json()["count"] == 1
    assert erp_client.get("/employees/1").json()["name"] == "테스트홍길동"
    r = erp_client.put("/employees/1", json=employee_body(wage_amount=3_000_000))
    assert r.status_code == 200 and r.json()["wage_amount"] == 3_000_000
    assert r.json()["created_at"] == e["created_at"]
    assert erp_client.delete("/employees/1").status_code == 204
    assert erp_client.get("/employees/1").status_code == 404
    assert erp_client.delete("/employees/1").status_code == 404
    assert erp_client.put("/employees/1", json=employee_body()).status_code == 404


def test_not_found_and_bad_id(erp_client):
    r = erp_client.get("/employees/999")
    assert r.status_code == 404 and r.json() == {"error": "직원을 찾을 수 없습니다."}
    assert erp_client.get("/employees/abc").status_code == 422
    assert erp_client.get("/contracts/999").status_code == 404
    assert erp_client.delete("/contracts/999").status_code == 404


@pytest.mark.parametrize(("value", "status"), [(1, 201), (100_000_000, 201), (0, 422), (100_000_001, 422), (-1, 422), ("abc", 422), (1.5, 422), ("1000", 422)])
def test_wage_amount_bounds(erp_client, value, status):
    body = employee_body(wage_amount=value, nontaxable=0)
    assert erp_client.post("/employees", json=body).status_code == status


@pytest.mark.parametrize(("name", "status"), [
    ("가", 201), ("가" * 30, 201), ("", 422), ("   ", 422), ("가" * 31, 422),
    ("홍길동 900101-1234567", 422), ("홍길동 110-123-456789", 422),
])
def test_name_rules(erp_client, name, status):
    assert erp_client.post("/employees", json=employee_body(name=name)).status_code == status


def test_name_is_trimmed(erp_client):
    assert erp_client.post("/employees", json=employee_body(name="  김하늘 ")).json()["name"] == "김하늘"


@pytest.mark.parametrize("extra", [{"resident_number": "900101-1234567"}, {"account_number": "110-123-456789"}, {"foo": 1}])
def test_unknown_fields_rejected_without_echo(erp_client, extra):
    r = erp_client.post("/employees", json={**employee_body(), **extra})
    assert r.status_code == 422
    body = r.json()
    assert body["error"] == "입력값이 올바르지 않습니다."
    assert body["fields"][0]["message"] == "저장하지 않는 항목입니다."
    text = r.text
    for value in extra.values():
        assert str(value) not in text
    assert "테스트홍길동" not in text


@pytest.mark.parametrize(("overrides", "status"), [
    ({"dependents": 1, "children": 0}, 201), ({"dependents": 100, "children": 0}, 201),
    ({"dependents": 0, "children": 0}, 422), ({"dependents": 101, "children": 0}, 422),
    ({"dependents": 3, "children": 2}, 201), ({"dependents": 3, "children": 3}, 422),
    ({"wage_amount": 200_000, "nontaxable": 200_000}, 201), ({"wage_amount": 200_000, "nontaxable": 200_001}, 422),
])
def test_family_and_nontaxable(erp_client, overrides, status):
    assert erp_client.post("/employees", json=employee_body(**overrides)).status_code == status


@pytest.mark.parametrize(("overrides", "status"), [
    ({"hire_date": "2026-02-30"}, 422), ({"hire_date": "26-03-02"}, 422), ({"hire_date": "2026/03/02"}, 422),
    ({"termination_date": "2026-03-01"}, 422), ({"termination_date": "2026-03-02"}, 201),
    ({"start_time": "9:00"}, 422), ({"start_time": "25:00"}, 422),
    ({"start_time": "18:00", "end_time": "18:00"}, 422), ({"start_time": "18:00", "end_time": "09:00"}, 422),
    ({"start_time": "09:00", "end_time": ...}, 422),
    ({"work_days": ["월", "월"]}, 422), ({"work_days": ["월요일"]}, 422), ({"work_days": ["월"] * 8}, 422),
    ({"contract_type": "permanent", "end_date": "2026-12-31"}, 422), ({"contract_type": "fixed_term"}, 422),
    ({"contract_type": "fixed_term", "end_date": "2026-12-31"}, 201), ({"contract_type": "fixed_term", "end_date": "2026-03-01"}, 422),
    ({"employment_type": "contractor"}, 422),
])
def test_date_time_contract_rules(erp_client, overrides, status):
    assert erp_client.post("/employees", json=employee_body(**overrides)).status_code == status


def test_work_days_are_sorted(erp_client):
    r = erp_client.post("/employees", json=employee_body(work_days=["금", "월", "수"]))
    assert r.json()["work_days"] == ["월", "수", "금"]


@pytest.mark.parametrize(("overrides", "status"), [
    ({"employment_type": "freelancer", "wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0}, 422),
    ({"wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0, "work_days": [], "start_time": ..., "end_time": ...}, 422),
    ({"wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0, "weekly_hours": 80}, 201),
    ({"wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0, "weekly_hours": 80.1}, 422),
    ({"wage_type": "hourly", "wage_amount": 11_000, "nontaxable": 0, "weekly_hours": 0}, 422),
    ({"start_time": "09:00", "end_time": "10:00", "break_minutes": 60}, 422),
])
def test_hourly_and_freelancer_rules(erp_client, overrides, status):
    assert erp_client.post("/employees", json=employee_body(**overrides)).status_code == status


def test_missing_required_lists_field_names_only(erp_client):
    body = employee_body()
    del body["hire_date"]
    r = erp_client.post("/employees", json=body)
    assert r.status_code == 422
    assert {"field": "hire_date", "message": "필수 항목입니다."} in r.json()["fields"]
    assert "테스트홍길동" not in r.text


def test_employee_limit(erp_client, monkeypatch):
    monkeypatch.setattr(settings, "max_employees", 2)
    from app.store import reset_stores

    reset_stores()
    for _ in range(2):
        assert erp_client.post("/employees", json=employee_body()).status_code == 201
    r = erp_client.post("/employees", json=employee_body())
    assert r.status_code == 400 and r.json() == {"error": "직원은 최대 2명까지 등록할 수 있습니다."}
    assert erp_client.get("/employees").json()["count"] == 2


@pytest.mark.parametrize(("host", "status"), [("evil.example", 400), ("127.0.0.1:8000", 200), ("localhost", 200), ("localhost:8000", 200)])
def test_local_host_check(erp_client, host, status):
    r = erp_client.get("/health", params={"deep": False}, headers={"host": host})
    assert r.status_code == status
    r = erp_client.get("/employees", headers={"host": host})
    assert r.status_code == status


def test_host_check_off_in_demo(erp_client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    r = erp_client.get("/health", params={"deep": False}, headers={"host": "tax-labor.modal.run"})
    assert r.status_code == 200


def test_huge_ids_are_422_not_500(erp_client):
    assert erp_client.get("/employees/99999999999999999999").status_code == 422
    assert erp_client.get("/contracts", params={"employee_id": "99999999999999999999"}).status_code == 422
    assert erp_client.get("/employees/0").status_code == 422


@pytest.mark.parametrize(("origin", "status"), [
    ("http://evil.example", 403), ("null", 403), ("http://localhost:8501", 200), ("http://127.0.0.1:8501", 200), (None, 200),
])
def test_cross_site_post_blocked(erp_client, origin, status):
    erp_client.post("/employees", json=employee_body())
    headers = {"content-type": "text/plain"} | ({"origin": origin} if origin else {})
    assert erp_client.post("/payroll/2026-04/calculate", headers=headers).status_code == status
    # 읽기 요청은 Origin과 무관 (브라우저가 응답을 읽지 못한다: CORS 미사용)
    assert erp_client.get("/employees", headers={"origin": "http://evil.example"}).status_code == 200


@pytest.mark.parametrize(("overrides", "expected"), [
    ({"wage_amount": 0}, "1 이상이어야 합니다."),
    ({"wage_amount": 100_000_001, "nontaxable": 0}, "100,000,000 이하여야 합니다."),
    ({"wage_amount": "abc"}, "정수(원 단위 숫자)로 입력하세요."),
    ({"name": "가" * 31}, "30자 이하로 입력하세요."),
    ({"employment_type": "x"}, "허용된 값 중에서 고르세요."),
])
def test_validation_messages_are_korean(erp_client, overrides, expected):
    r = erp_client.post("/employees", json=employee_body(**overrides))
    assert r.status_code == 422
    assert expected in [f["message"] for f in r.json()["fields"]]
    assert not any(c.isascii() and c.isalpha() for f in r.json()["fields"] for c in f["message"] if c not in "JSON")
