"""계약서 API: 도구 결과와 글자 단위 일치, 필수값 부족, 프리랜서 거절, 목록·삭제 (명세 2026-12-17 "계약서")."""
from app.api_erp import contract_args
from app.tools.contract import generate_employment_contract
from tests.conftest import BUSINESS_BODY, employee_body


def test_create_contract_matches_tool(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    employee = erp_client.post("/employees", json=employee_body()).json()
    r = erp_client.post("/employees/1/contracts")
    assert r.status_code == 201
    body = r.json()
    assert body["saved"] is True and body["employee_id"] == 1
    assert "테스트홍길동" in body["contract_markdown"] and "테스트상회" in body["contract_markdown"]
    business = erp_client.get("/business").json()
    tool = generate_employment_contract(**contract_args(employee, business))
    assert body["contract_markdown"] == tool.contract_markdown
    saved = erp_client.get(f"/contracts/{body['contract_id']}").json()
    assert saved["contract_markdown"] == tool.contract_markdown
    assert saved["input"]["employee_name"] == "테스트홍길동"


def test_missing_fields_not_saved(erp_client):
    erp_client.post("/employees", json=employee_body(workplace=..., job_description=...))
    r = erp_client.post("/employees/1/contracts")
    assert r.status_code == 200
    body = r.json()
    assert body["saved"] is False
    assert "근무 장소" in body["missing_fields"] and "업무 내용" in body["missing_fields"]
    assert "사업장(사업주) 이름" in body["missing_fields"]  # 사업장 미등록
    assert erp_client.get("/contracts").json()["count"] == 0


def test_workplace_falls_back_to_business_address(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    erp_client.post("/employees", json=employee_body(workplace=...))
    body = erp_client.post("/employees/1/contracts").json()
    assert body["saved"] is True
    assert BUSINESS_BODY["address"] in body["contract_markdown"]


def test_freelancer_rejected(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    erp_client.post("/employees", json=employee_body(employment_type="freelancer", nontaxable=0))
    r = erp_client.post("/employees/1/contracts")
    assert r.status_code == 400 and r.json() == {"error": "프리랜서는 근로계약서 대상이 아닙니다."}
    assert erp_client.post("/employees/99/contracts").status_code == 404


def test_list_filter_and_delete(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    erp_client.post("/employees", json=employee_body())
    erp_client.post("/employees", json=employee_body(name="둘째"))
    for eid in (1, 1, 2):
        assert erp_client.post(f"/employees/{eid}/contracts").status_code == 201
    listed = erp_client.get("/contracts", params={"employee_id": 1}).json()
    assert listed["count"] == 2 and {c["employee_id"] for c in listed["contracts"]} == {1}
    assert listed["contracts"][0]["employee_name"] == "테스트홍길동"
    assert listed["contracts"][0]["contract_type"] == "permanent"
    assert "contract_markdown" not in listed["contracts"][0]
    assert erp_client.get("/contracts").json()["count"] == 3
    assert erp_client.delete("/contracts/1").status_code == 204
    assert erp_client.get("/contracts/1").status_code == 404


def test_contract_blocks_delete_until_forced(erp_client):
    erp_client.put("/business", json=BUSINESS_BODY)
    erp_client.post("/employees", json=employee_body())
    erp_client.post("/employees/1/contracts")
    r = erp_client.delete("/employees/1")
    assert r.status_code == 409 and "3년" in r.json()["error"]
    assert erp_client.delete("/employees/1?force=true").status_code == 204
    assert erp_client.get("/contracts").json()["count"] == 0
