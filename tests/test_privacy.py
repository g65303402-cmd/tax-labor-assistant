"""개인정보: 로그·오류 본문에 이름 없음, 422 입력값 숨김, LLM·관측 모듈 import 금지, README 안내 (명세 2026-12-17 "개인정보")."""
import ast
import logging
from pathlib import Path

import pytest

from app.pii import SENSITIVE_ID_MESSAGE, contains_sensitive_id
from tests.conftest import BUSINESS_BODY, employee_body

ROOT = Path(__file__).resolve().parents[1]
NAME = "테스트홍길동"


def test_name_never_logged_or_echoed(erp_client, caplog):
    caplog.set_level(logging.DEBUG)
    bodies = []
    erp_client.put("/business", json=BUSINESS_BODY)
    erp_client.post("/employees", json=employee_body())
    erp_client.put("/employees/1", json=employee_body(wage_amount=3_000_000))
    bodies.append(erp_client.post("/employees", json=employee_body(hire_date="bad")).text)
    bodies.append(erp_client.post("/employees", json={**employee_body(), "resident_number": "x"}).text)
    bodies.append(erp_client.put("/employees/1", json=employee_body(children=9)).text)
    erp_client.post("/employees/1/contracts")
    erp_client.post("/payroll/2026-04/calculate")
    erp_client.post("/payroll/2026-04/finalize", json={"confirm": True})
    bodies.append(erp_client.delete("/employees/1").text)
    bodies.append(erp_client.post("/payroll/2026-04/calculate").text)
    erp_client.delete("/employees/1?force=true")
    bodies.append(erp_client.get("/employees/1").text)
    assert NAME not in caplog.text
    for body in bodies:
        assert NAME not in body
        assert "2800000" not in body and "3000000" not in body


def test_sensitive_ids_in_text_fields(erp_client):
    for field in ("job_description", "workplace", "pay_method"):
        r = erp_client.post("/employees", json=employee_body(**{field: "국민 123-456789-01-234"}))
        assert r.status_code == 422
        assert SENSITIVE_ID_MESSAGE in r.text and "123-456789" not in r.text
    assert contains_sensitive_id("900101-1234567")
    assert not contains_sensitive_id("010-1234-5678")  # 전화번호는 오탐을 막으려고 거르지 않는다


def test_no_llm_or_observability_imports():
    files = [*sorted((ROOT / "app" / "store").glob("*.py")), ROOT / "app" / "payroll_service.py", ROOT / "app" / "api_erp.py", ROOT / "app" / "employee_context.py"]
    banned = ("app.agent", "app.llm", "app.observability", "openai", "langfuse")
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                assert not any(name == b or name.startswith(b + ".") for b in banned), f"{path.name}: {name}"


def test_readme_data_section():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for phrase in ("storage/business.db", "600", "FileVault", "백업", "삭제", "가상 직원", "Langfuse"):
        assert phrase in readme, phrase


@pytest.mark.parametrize("text", [
    "900101.1234567", "900101_1234567", "900101 - 1234567", "9001011 234567", "900101-9234567",
    "900101-1\u200b234567", "110123456789", "110–123–456789", "９００１０１-１２３４５６７", "국민 123-456789-01-234",
])
def test_sensitive_id_variants_rejected(text):
    assert contains_sensitive_id(text)


@pytest.mark.parametrize("text", [
    "010-1234-5678", "01012345678", "02-123-4567", "0212345678", "2026-03-02", "서울 샘플구 예시로 12-3 101동 1203호",
    "주 5일 09:00~18:00 근무", "",
])
def test_ordinary_text_allowed(text):
    assert not contains_sensitive_id(text)


def test_unknown_key_name_not_echoed(erp_client):
    r = erp_client.post("/employees", json={**employee_body(), "홍길동 010-1111-2222": "x"})
    assert r.status_code == 422 and "홍길동" not in r.text
    assert r.json()["fields"][0]["field"] == "(알 수 없는 항목)"
