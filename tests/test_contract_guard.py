"""계약서 생성 확인 가드레일 테스트: 계약서를 만들지 않았는데 만들었다고 답하는 경우 (실제 LLM 없이)."""
import json
from types import SimpleNamespace

import pytest

from app import agent, guardrails
from app.config import settings

FULL = {
    "employer_name": "행복카페", "employee_name": "김철수", "start_date": "2026-12-20", "workplace": "서울",
    "job_description": "홀 서빙", "work_days": ["월", "화", "수"], "start_time": "09:00", "end_time": "18:00",
    "break_minutes": 60, "wage_type": "hourly", "wage_amount": 11_000, "pay_day": 10, "employees": 6,
}
FAKE = "**[김철수 근로계약서 요약]**\n- 근로자: 김철수\n- 시급: 11,000원"
ASK = "김철수 근로계약서를 만들기 위해 업무 내용을 알려주세요."
Q = "이번엔 김철수 계약서도 만들어줘."


def _text(content: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))])


def _tool(args: dict):
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name=agent.CONTRACT_TOOL, arguments=json.dumps(args)))
    msg = SimpleNamespace(content=None, tool_calls=[call], model_dump=lambda **_: {"role": "assistant", "content": ""})
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    calls: list = []

    def install(*replies):
        queue = list(replies)

        def fake_chat(messages, tools=None, reasoning_effort=None):
            calls.append({"messages": list(messages), "effort": reasoning_effort})
            return queue.pop(0)

        monkeypatch.setattr(agent, "chat", fake_chat)
        return calls

    return install


def test_fake_summary_triggers_tool_call_and_real_document(llm):
    calls = llm(_text(FAKE), _tool(FULL), _text("김철수 근로계약서를 만들었습니다."))
    res = agent.answer(Q)
    assert len(res["documents"]) == 1
    assert [g["action"] for g in res["guardrail"] if g["rule"] == "fake_contract"] == ["retried", "rewritten"]
    assert calls[1]["messages"][-1]["content"] == guardrails.CONTRACT_NUDGE
    assert calls[1]["effort"] is None  # 다시 도구를 고르는 호출은 thinking을 켠다


def test_repeated_fake_gets_warning(llm):
    llm(_text(FAKE), _text(FAKE))
    res = agent.answer(Q)
    assert not res["documents"] and res["answer"].startswith(guardrails.CONTRACT_NOT_MADE)
    assert [g["action"] for g in res["guardrail"]] == ["retried", "corrected"]


def test_missing_fields_then_fake_claim_is_caught(llm):
    # 도구는 불렀지만 빠진 값이 있어 문서가 없는데, '작성되었습니다'라고 답한 경우
    llm(_tool({"employee_name": "김철수"}), _text("김철수 근로계약서가 작성되었습니다."), _text(ASK))
    res = agent.answer(Q)
    assert res["answer"] == ASK and res["guardrail"] == [{"rule": "fake_contract", "action": "retried"}]


def test_asking_for_info_is_not_flagged(llm):
    llm(_text(ASK))
    res = agent.answer(Q)
    assert res["answer"] == ASK and res["guardrail"] == []


def test_real_document_with_claim_is_fine(llm):
    llm(_tool(FULL), _text("김철수 근로계약서가 작성되었습니다."))
    res = agent.answer(Q)
    assert res["documents"] and res["guardrail"] == []


def test_non_contract_question_not_checked(llm):
    llm(_text("계약서 요약: 주휴수당은 ..."))
    assert agent.answer("주휴수당 얼마예요?")["guardrail"] == []


def test_disabled_guardrail_skips_check(llm, monkeypatch):
    llm(_text(FAKE))
    monkeypatch.setattr(settings, "guardrail_enabled", False)
    res = agent.answer(Q)
    assert res["answer"] == FAKE and res["guardrail"] == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (FAKE, True),
        ("김철수 근로계약서가 작성되었습니다.", True),
        ("근로계약서를 만들었습니다.", True),
        ("작성된 근로계약서 내용은 다음과 같습니다", True),
        ("근로계약서 작성이 완료되었습니다.", True),
        (ASK, False),
        ("계약서는 아직 만들어지지 않았습니다.", False),
        ("정보를 알려주시면 계약서를 작성해 드리겠습니다.", False),
        ("계약서가 작성되면 화면에 표시됩니다.", False),
    ],
)
def test_claims_contract_detector(answer, expected):
    assert guardrails.claims_contract(Q, answer) is expected


def test_fake_on_last_step_keeps_answer_with_warning(llm, monkeypatch):
    # 마지막 단계에서 지어낸 답이 나오면 다시 부르지 않고 경고를 붙여 돌려준다 (답이 사라지지 않음)
    monkeypatch.setattr(agent, "MAX_STEPS", 1)
    llm(_text(FAKE))
    res = agent.answer(Q)
    assert res["answer"].startswith(guardrails.CONTRACT_NOT_MADE) and FAKE in res["answer"]
    assert [g["action"] for g in res["guardrail"]] == ["corrected"]


@pytest.mark.parametrize(("question", "answer"), [
    # QA 지적: 계약서를 만들어 달라는 요청이 아니면 "작성된 계약서" 같은 표현이 자연스럽다 (오탐 방지)
    ("근로계약서 꼭 써야 하나요?", "서면으로 작성된 근로계약서를 교부해야 합니다."),
    ("사장님이 작성한 계약서 검토해줄래?", "사장님이 작성한 계약서에는 휴게시간이 빠져 있습니다."),
    ("방금 만든 계약서 요약해줘", "계약서 요약: 김철수, 시급 11,000원"),
    ("생성된 계약서에 주휴일은 뭐로 돼 있어?", "생성된 계약서에 주휴일은 일요일입니다."),
    ("근로계약서 작성해야 하나요?", "네, 작성한 근로계약서를 교부해야 합니다."),
])
def test_non_creation_questions_not_flagged(question, answer):
    assert guardrails.claims_contract(question, answer) is False


@pytest.mark.parametrize("question", [
    "이번엔 김철수 계약서도 만들어줘.",
    "김철수도 같은 조건으로 계약서 만들어 주세요",
    "홍길동 근로계약서 작성해줘",
    "계약서 다시 써줘",
])
def test_creation_requests_still_checked(question):
    assert guardrails.claims_contract(question, FAKE) is True


def test_steps_exhausted_after_nudge_keeps_answer_and_log(llm, monkeypatch):
    # QA 지적: 다시 부른 뒤 도구만 계속 부르다 단계가 바닥나도 원래 답과 기록을 버리지 않는다
    monkeypatch.setattr(agent, "MAX_STEPS", 3)
    partial = {k: v for k, v in FULL.items() if k != "job_description"}
    llm(_text(FAKE), _tool(partial), _tool(partial))
    res = agent.answer(Q)
    assert not res["documents"]
    assert res["answer"].startswith(guardrails.CONTRACT_NOT_MADE) and FAKE in res["answer"]
    assert [g["action"] for g in res["guardrail"]] == ["retried", "corrected"]
