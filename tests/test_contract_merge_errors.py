"""QA 3단계: 근로계약서 입력값 병합과 오류 처리 테스트 (실제 LLM 없이)."""
import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from app import agent, main
from app.agent import _merge_draft
from app.tools.contract import generate_employment_contract

FULL = {
    "employer_name": "행복카페", "employee_name": "홍길동", "start_date": "2026-12-01", "workplace": "서울",
    "job_description": "홀", "work_days": ["월", "화", "수"], "start_time": "09:00", "end_time": "18:00",
    "break_minutes": 60, "wage_type": "hourly", "wage_amount": 11_000, "pay_day": 10, "employees": 6,
}


# ---- 입력값 병합 ----
def test_new_employee_keeps_only_employer_fields():
    merged = _merge_draft(FULL, {"employee_name": "김철수"})
    assert merged == {"employer_name": "행복카페", "workplace": "서울", "employees": 6, "employee_name": "김철수"}
    r = generate_employment_contract(**merged)
    assert not r.ready and "근무 요일" in r.missing_fields  # 이전 직원 근무 조건으로 계약서를 만들지 않는다


def test_same_employee_keeps_values():
    merged = _merge_draft(FULL, {"employee_name": "홍길동", "wage_amount": 12_000})
    assert merged["work_days"] == ["월", "화", "수"] and merged["wage_amount"] == 12_000


def test_switch_to_permanent_drops_end_date():
    fixed = _merge_draft(FULL, {"end_date": "2027-06-30"})
    assert fixed["contract_type"] == "fixed_term"  # 종료일을 받으면 기간제
    perm = _merge_draft(fixed, {"contract_type": "permanent"})
    assert "end_date" not in perm
    r = generate_employment_contract(**perm)
    assert r.ready and "2027" not in r.contract_markdown and "기간의 정함이 없는" in r.contract_markdown


@pytest.mark.parametrize("key", ["wage_amount", "pay_day"])
def test_zero_does_not_erase_known_value(key):
    assert _merge_draft(FULL, {key: 0})[key] == FULL[key]


def test_employees_zero_is_kept():
    # 상시 근로자 수 0은 첫 직원이라는 정상값이라 다른 0과 달리 저장한다
    assert _merge_draft({}, {"employees": 0})["employees"] == 0


def test_unknown_keys_from_client_are_dropped():
    merged = _merge_draft({"evil": "x", "employee_name": "홍길동"}, {"pay_method": "현금", "wage_amount": 11_000})
    assert merged == {"employee_name": "홍길동", "wage_amount": 11_000}


def test_permanent_with_end_date_warns_and_omits():
    r = generate_employment_contract(**{**FULL, "contract_type": "permanent", "end_date": "2027-06-30"})
    assert r.ready and "2027-06-30" not in r.contract_markdown
    assert any("종료일" in w for w in r.warnings)


@pytest.mark.parametrize("name", ["홍길동님", "홍길동 ", "홍 길동", "홍길동씨"])
def test_same_person_with_honorific_keeps_values(name):
    assert _merge_draft(FULL, {"employee_name": name})["work_days"] == ["월", "화", "수"]


def test_agent_warns_when_end_date_dropped(monkeypatch):
    queue = [_tool_reply("generate_employment_contract", {"contract_type": "permanent"}), _text_reply("정규직으로 바꿨습니다.")]
    monkeypatch.setattr(agent, "chat", lambda *a, **k: queue.pop(0))
    res = agent.answer("정규직으로 바꿔줘", contract_draft={**FULL, "end_date": "2027-06-30", "contract_type": "fixed_term"})
    assert res["documents"] and any("2027-06-30" in w for w in res["tool_calls"][0]["result"]["warnings"])


# ---- 도구 오류 ----
def test_search_law_bad_args_returns_error():
    assert "error" in agent._execute("search_law", {"q": "연차"})


def test_search_law_internal_failure_returns_safe_error(monkeypatch):
    def boom(**_):
        raise RuntimeError("/secret/path qdrant down")

    monkeypatch.setattr(agent, "search_law", boom)
    res = agent._execute("search_law", {"query": "연차"})
    assert "error" in res and "secret" not in res["error"]


def _tool_reply(name: str, args: dict):
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name=name, arguments=json.dumps(args)))
    msg = SimpleNamespace(content=None, tool_calls=[call], model_dump=lambda **_: {"role": "assistant", "content": ""})
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _text_reply(text: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])


def test_agent_survives_tool_error(monkeypatch):
    queue = [_tool_reply("search_law", {}), _text_reply("검색에 실패해 답하기 어렵습니다.")]
    monkeypatch.setattr(agent, "chat", lambda *a, **k: queue.pop(0))
    res = agent.answer("연차 규정 알려줘")
    assert res["answer"] and "error" in res["tool_calls"][0]["result"]


# ---- API 오류 응답 ----
client = TestClient(main.app)


def test_chat_returns_503_json_when_llm_down(monkeypatch):
    def down(*_a, **_k):
        raise openai.APIConnectionError(request=httpx.Request("POST", "http://localhost:11434/v1/chat/completions"))

    monkeypatch.setattr(agent, "chat", down)
    r = client.post("/chat", json={"message": "안녕"})
    assert r.status_code == 503 and "error" in r.json() and "11434" not in r.json()["error"]


def test_chat_returns_500_json_on_unexpected_error(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("내부 경로 /Users/secret")

    monkeypatch.setattr(agent, "answer", broken)
    r = client.post("/chat", json={"message": "안녕"})
    assert r.status_code == 500 and "secret" not in r.json()["error"]
