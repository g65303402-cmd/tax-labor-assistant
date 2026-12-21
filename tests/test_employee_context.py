"""AI 상담 × 등록 직원 정보: 이름 찾기, 빈 인자만 채우기, 허용 조건, Langfuse 가림 (3단계 명세 "AI 상담과 직원 데이터 연결")."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from app import agent, employee_context, observability
from app.config import settings
from app.tools.payroll import monthly_standard_hours
from app.tools.registry import ALLOWED_ARGS
from app.tools.withholding import net_pay
from tests.conftest import BUSINESS_BODY, employee_body

KIM = {"id": 1, "name": "김하늘", "employment_type": "employee", "hire_date": "2025-03-02", "termination_date": None,
       "wage_type": "monthly", "wage_amount": 2_800_000, "weekly_hours": 40.0, "dependents": 3, "children": 1,
       "nontaxable": 200_000}
LEE = {**KIM, "id": 2, "name": "이보람", "wage_type": "hourly", "wage_amount": 11_000, "weekly_hours": 20.0,
       "dependents": 1, "children": 0, "nontaxable": 0}
PARK = {**KIM, "id": 3, "name": "박서준", "employment_type": "freelancer", "wage_amount": 1_500_000}
BIZ = {"employee_count": 3, "company_size": "under_150"}


@pytest.mark.parametrize(("question", "expected"), [
    ("김하늘 실수령액 얼마야?", 1),
    ("김 하늘 월급 실수령액", 1),  # 띄어쓰기 무시
    ("이보람 주휴수당", 2),
    ("실수령액 알려줘", None),
    ("김하늘이랑 이보람 둘 다 계산해줘", "ambiguous"),
])
def test_find_employee(question, expected):
    m = employee_context.find_employee(question, [KIM, LEE, PARK])
    if expected == "ambiguous":
        assert m.employee is None and m.note == employee_context.AMBIGUOUS_NOTE
    else:
        assert (m.employee or {}).get("id") == expected


def test_same_name_twice_is_ambiguous_and_longer_name_wins():
    twin = {**KIM, "id": 9}
    assert employee_context.find_employee("김하늘 월급", [KIM, twin]).note == employee_context.AMBIGUOUS_NOTE
    longer = {**KIM, "id": 10, "name": "김하늘B"}
    assert employee_context.find_employee("김하늘B 월급", [KIM, longer]).employee["id"] == 10
    short = {**KIM, "id": 11, "name": "김"}
    assert employee_context.find_employee("김밥 사장 월급", [short]).employee is None  # 한 글자 이름은 쓰지 않는다


def test_all_default_args_are_real_tool_args():
    for tool in ALLOWED_ARGS:
        for emp in (KIM, LEE, PARK, {**KIM, "termination_date": "2026-10-31"}):
            keys = set(employee_context.defaults_for(tool, emp, BIZ, today=date(2026, 12, 17)))
            assert keys <= ALLOWED_ARGS[tool], (tool, keys - ALLOWED_ARGS[tool])
    assert employee_context.defaults_for("generate_employment_contract", KIM, BIZ) == {}
    assert employee_context.defaults_for("vat_estimate", KIM, BIZ) == {}
    for tool in ALLOWED_ARGS:  # 이름 같은 식별 값은 어떤 도구에도 채우지 않는다
        assert "employee_name" not in employee_context.defaults_for(tool, KIM, BIZ)


def test_fill_only_empty_args():
    merged, filled = employee_context.fill("net_pay", {"monthly_wage": 3_000_000}, KIM, BIZ)
    assert merged["monthly_wage"] == 3_000_000  # 사용자가 말한 값 우선
    assert merged["dependents"] == 3 and merged["children"] == 1 and merged["nontaxable"] == 200_000
    assert "monthly_wage" not in filled and {"dependents", "children", "nontaxable"} <= set(filled)
    merged, _ = employee_context.fill("net_pay", {"dependents": None, "children": ""}, KIM, BIZ)
    assert merged["dependents"] == 3 and merged["children"] == 1


def test_hourly_and_freelancer_defaults():
    lee = employee_context.defaults_for("net_pay", LEE, BIZ)
    assert lee["monthly_wage"] == 11_000 * monthly_standard_hours(20) and lee["nontaxable"] == 0
    assert employee_context.defaults_for("weekly_holiday_pay", LEE, BIZ) == {"hourly_wage": 11_000, "weekly_hours": 20.0}
    assert employee_context.defaults_for("net_pay", PARK, BIZ) == {"company_size": "under_150"}
    assert employee_context.defaults_for("freelancer_withholding", PARK, BIZ) == {"payment": 1_500_000}
    leave = employee_context.defaults_for("annual_leave_days", KIM, BIZ, today=date(2026, 12, 17))
    assert leave["service_months"] == 21
    sev = employee_context.defaults_for("severance_pay", {**KIM, "termination_date": "2026-10-31"}, BIZ)
    assert sev["start_date"] == "2025-03-02" and sev["last_work_date"] == "2026-10-31"


# ---- /chat 연결 (가짜 LLM) ----
def _reply(content=None, calls=None):
    msg = SimpleNamespace(content=content, tool_calls=calls, model_dump=lambda **_: {"role": "assistant", "content": content})
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _call(name, args):
    return SimpleNamespace(id="c1", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


@pytest.fixture
def chat_with_tool(monkeypatch):
    """첫 호출은 net_pay 도구(인자 없음 또는 지정값), 둘째 호출은 도구 결과를 그대로 말하는 가짜 LLM."""
    seen: dict = {}

    def install(args):
        steps = iter([_reply(calls=[_call("net_pay", args)]), None])

        def fake_chat(messages, tools=None, reasoning_effort=None):
            item = next(steps)
            if item is None:
                seen["tool_result"] = json.loads(messages[-1]["content"])
                seen["messages"] = messages
                return _reply(content="계산했습니다.")
            return item

        monkeypatch.setattr(agent, "chat", fake_chat)
        monkeypatch.setattr(settings, "guardrail_enabled", False)
        return seen

    return install


def _register(client):
    client.put("/business", json=BUSINESS_BODY)
    client.post("/employees", json=employee_body(name="김하늘"))


def test_chat_fills_from_registered_employee(erp_client, chat_with_tool, monkeypatch):
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    seen = chat_with_tool({})
    r = erp_client.post("/chat", json={"message": "김하늘 실수령액 얼마야?", "use_employee_data": True})
    assert r.status_code == 200
    used = r.json()["employee_context_used"]
    assert used["employee_id"] == 1 and {"monthly_wage", "dependents", "children", "nontaxable"} <= set(used["fields"])
    assert "2800000" not in json.dumps(used)  # 응답 기록에는 값이 없다
    expected = net_pay(monthly_wage=2_800_000, nontaxable=200_000, dependents=3, children=1, company_size="under_150")
    assert seen["tool_result"]["net_pay"] == expected.net_pay
    system = seen["messages"][0]["content"]
    # 로컬 LLM에는 맞은 직원 한 명의 등록 값만 준다. 다른 직원 정보·이름 목록은 넣지 않는다
    assert "monthly_wage (월급(원)): 2800000" in system and "김하늘" not in system


def test_user_value_wins(erp_client, chat_with_tool, monkeypatch):
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    seen = chat_with_tool({"monthly_wage": 3_000_000})
    r = erp_client.post("/chat", json={"message": "김하늘 월급 300만원이면?", "use_employee_data": True})
    assert seen["tool_result"]["monthly_wage"] == 3_000_000
    assert "monthly_wage" not in r.json()["employee_context_used"]["fields"]


@pytest.mark.parametrize("mode", ["toggle_off", "vllm", "demo"])
def test_not_used_when_not_allowed(erp_client, chat_with_tool, monkeypatch, mode):
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    if mode == "vllm":
        monkeypatch.setattr(settings, "llm_backend", "vllm")
    if mode == "demo":
        monkeypatch.setattr(settings, "demo_mode", True)
    seen = chat_with_tool({})
    body = {"message": "김하늘 실수령액 얼마야?", "use_employee_data": mode != "toggle_off"}
    r = erp_client.post("/chat", json=body)
    assert r.status_code == 200 and r.json()["employee_context_used"] is None
    assert "2800000" not in json.dumps(seen["messages"], ensure_ascii=False)
    assert "dependents" not in json.dumps(r.json()["tool_calls"])


def test_ambiguous_names_not_filled(erp_client, chat_with_tool, monkeypatch):
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    erp_client.post("/employees", json=employee_body(name="김하늘"))
    seen = chat_with_tool({})
    r = erp_client.post("/chat", json={"message": "김하늘 실수령액", "use_employee_data": True})
    used = r.json()["employee_context_used"]
    assert used["employee_id"] is None and used["note"] == employee_context.AMBIGUOUS_NOTE and used["fields"] == []
    assert "2800000" not in json.dumps(seen["messages"], ensure_ascii=False)


def test_response_shape_unchanged_without_context(erp_client, chat_with_tool):
    chat_with_tool({"monthly_wage": 2_000_000})
    body = erp_client.post("/chat", json={"message": "월급 200만원 실수령액"}).json()
    assert set(body) == {"answer", "tool_calls", "documents", "contract_draft", "guardrail", "latency_ms", "employee_context_used"}


# ---- Langfuse 가림 ----
def test_sensitive_request_masks_everything():
    data = {"input": "김하늘 실수령액", "args": {"monthly_wage": 2_800_000, "dependents": 3, "ok": True, "x": None}}
    assert observability.mask_pii(data=data) != observability.MASK  # 평소에는 구조 단위로 가림
    with observability.sensitive_request():
        masked = observability.mask_pii(data=data)
    assert masked == {"input": "[가림]", "args": {"monthly_wage": "[가림]", "dependents": "[가림]", "ok": True, "x": None}}
    assert observability.mask_pii(data={"q": "평소"}) == {"q": "평소"}  # 블록 밖에서는 원래대로


def test_chat_sets_sensitive_flag_during_answer(erp_client, monkeypatch):
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    recorded = []

    def fake_answer(question, history, draft, tool_defaults=None, employee_profile=None):
        recorded.append(observability.mask_pii(data={"question": question, "wage": 2_800_000}))
        return {"answer": "", "tool_calls": [], "documents": [], "contract_draft": {}, "guardrail": [], "latency_ms": 0}

    monkeypatch.setattr(agent, "answer", fake_answer)
    erp_client.post("/chat", json={"message": "김하늘 실수령액", "use_employee_data": True})
    erp_client.post("/chat", json={"message": "그럼 4대보험은?", "use_employee_data": True})
    erp_client.post("/chat", json={"message": "그냥 질문", "use_employee_data": False})
    assert recorded[0] == {"question": "[가림]", "wage": "[가림]"}
    # 이름 없는 후속 질문도 history에 직원 금액이 있을 수 있어 모두 가린다 (보안 감사 지적)
    assert recorded[1] == {"question": "[가림]", "wage": "[가림]"}
    assert recorded[2]["question"] == "그냥 질문"  # 토글을 끈 요청은 평소 규칙


@pytest.mark.parametrize("url,allowed", [
    ("http://localhost:11434/v1", True), ("http://127.0.0.1:11434/v1", True),
    ("http://[::1]:11434/v1", True), ("http://192.168.0.5:11434/v1", False), ("https://example.com/v1", False),
])
def test_context_only_with_loopback_llm(monkeypatch, url, allowed):
    from app import main
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "llm_base_url", url)
    assert main.employee_context_allowed() is allowed


# ---- 검수 지적 (qa) ----
def test_prefix_name_mentioned_separately_is_ambiguous():
    staff = [{"id": 1, "name": "김하늘"}, {"id": 2, "name": "김하늘B"}]
    assert employee_context.find_employee("김하늘B 실수령액", staff).employee["id"] == 2
    m = employee_context.find_employee("김하늘B와 김하늘 둘 다 실수령액", staff)
    assert m.employee is None and m.note == employee_context.AMBIGUOUS_NOTE


@pytest.mark.parametrize("mode", ["vllm", "demo"])
def test_store_not_read_when_not_allowed(erp_client, chat_with_tool, monkeypatch, mode):
    import app.store as store_mod
    monkeypatch.setattr(settings, "llm_backend", "vllm" if mode == "vllm" else "ollama")
    monkeypatch.setattr(settings, "demo_mode", mode == "demo")
    calls = []
    monkeypatch.setattr(store_mod, "get_store", lambda *a, **k: calls.append(1))
    chat_with_tool({})
    erp_client.post("/chat", json={"message": "김하늘 실수령액", "use_employee_data": True})
    assert calls == []


def test_hint_gives_local_llm_registered_values(erp_client, chat_with_tool, monkeypatch):
    """실사용에서 LLM이 도구를 부르지 않고 월급을 되물었다. 등록 직원이면 안내와 그 직원의 등록 값을 로컬 LLM에 준다."""
    monkeypatch.setattr(settings, "llm_backend", "ollama")
    _register(erp_client)
    seen = chat_with_tool({})
    erp_client.post("/chat", json={"message": "김하늘 실수령액 얼마야?", "use_employee_data": True})
    system = seen["messages"][0]["content"]
    # 로컬 LLM에는 등록 값을 준다 (안내만으로는 9B 모델이 월급을 되물었다). 식별 정보(이름 외 연락처 등)는 넣지 않는다
    assert agent.EMPLOYEE_HINT in system and "monthly_wage (월급(원)): 2800000" in system
    seen2 = chat_with_tool({})
    erp_client.post("/chat", json={"message": "월급 200만원 실수령액", "use_employee_data": True})
    assert agent.EMPLOYEE_HINT not in seen2["messages"][0]["content"]  # 직원을 못 찾으면 안내 없음


def test_minimum_wage_uses_hourly_for_hourly_employee_and_monthly_for_salaried():
    from app.employee_context import fill
    from app.tools.registry import run_tool

    hourly_emp = {"name": "박알바", "employment_type": "regular", "wage_type": "hourly", "wage_amount": 10_320,
                  "weekly_hours": 48, "hire_date": "2026-01-02"}
    args, _ = fill("check_minimum_wage", {}, hourly_emp, {"employee_count": 10})
    assert args["hourly_wage"] == 10_320 and "monthly_wage" not in args
    assert run_tool("check_minimum_wage", args)["compliant"] is True  # 월 환산 비교였다면 5인 이상·48시간에서 '부족'

    salaried = {"name": "김월급", "employment_type": "regular", "wage_type": "monthly", "wage_amount": 2_000_000,
                "weekly_hours": 40, "hire_date": "2026-01-02"}
    args, _ = fill("check_minimum_wage", {"hourly_wage": 10_320}, salaried, {"employee_count": 6})
    assert "hourly_wage" not in args and args["monthly_wage"] == 2_000_000
    assert run_tool("check_minimum_wage", args)["compliant"] is False
