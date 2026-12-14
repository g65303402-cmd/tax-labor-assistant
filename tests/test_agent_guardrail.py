"""에이전트의 출력 검증 흐름 테스트 (실제 LLM 대신 가짜 응답을 넣는다)."""
from types import SimpleNamespace

import pytest

from app import agent
from app.config import settings

WRONG = "네, 상시 3명이라면 주휴수당 지급 의무가 없습니다."
RIGHT = "아니요, 3명이어도 주휴수당을 지급해야 합니다 (근로기준법 제55조 제1항)."


def _reply(content: str):
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


@pytest.fixture
def fake_llm(monkeypatch):
    """chat()이 차례대로 돌려줄 답변 목록을 정하고, 실제 호출 기록을 남긴다."""
    calls: list[list] = []

    def install(*answers: str):
        queue = list(answers)

        def fake_chat(messages, tools=None, reasoning_effort=None):
            calls.append(messages)
            return _reply(queue.pop(0))

        monkeypatch.setattr(agent, "chat", fake_chat)
        return calls

    return install


def test_wrong_answer_is_rewritten(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    calls = fake_llm(WRONG, RIGHT)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"] == RIGHT
    assert res["guardrail"] == [{"rule": "under5_weekly_holiday", "action": "rewritten"}]
    assert "제55조 제1항" in calls[1][-1]["content"]  # 다시 쓰게 할 때 올바른 사실을 준다


def test_still_wrong_after_rewrite_gets_correction_note(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    fake_llm(WRONG, WRONG)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"].startswith("> ⚠️ 정정: 주휴수당은 상시 4명 이하 사업장에도 적용됩니다")
    assert res["guardrail"] == [{"rule": "under5_weekly_holiday", "action": "corrected"}]


def test_disabled_guardrail_leaves_answer(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", False)
    calls = fake_llm(WRONG)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"] == WRONG and res["guardrail"] == [] and len(calls) == 1


def test_correct_answer_costs_no_extra_llm_call(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    calls = fake_llm(RIGHT)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"] == RIGHT and res["guardrail"] == [] and len(calls) == 1


@pytest.mark.parametrize("empty", ["", None, "   "])
def test_empty_rewrite_keeps_original_with_correction(fake_llm, monkeypatch, empty):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    fake_llm(WRONG, empty)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"].startswith("> ⚠️ 정정") and res["answer"].endswith(WRONG)  # 빈 답을 내보내지 않는다
    assert res["guardrail"] == [{"rule": "under5_weekly_holiday", "action": "corrected_rewrite_failed"}]


def test_rewrite_exception_keeps_original_with_correction(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    replies = iter([_reply(WRONG)])

    def flaky_chat(messages, tools=None, reasoning_effort=None):
        try:
            return next(replies)
        except StopIteration:
            raise TimeoutError("LLM 서버 응답 없음") from None

    monkeypatch.setattr(agent, "chat", flaky_chat)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert res["answer"].startswith("> ⚠️ 정정") and res["answer"].endswith(WRONG)
    assert res["guardrail"] == [{"rule": "under5_weekly_holiday", "action": "corrected_rewrite_failed"}]


def test_new_violation_in_rewrite_is_logged(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    new_wrong = "3명이어도 주휴수당을 지급해야 합니다. 다만 5인 미만은 퇴직금 의무가 없습니다."
    fake_llm(WRONG, new_wrong)
    res = agent.answer("직원 3명인데 주휴수당도 안 줘도 되죠?")
    assert {"rule": "under5_weekly_holiday", "action": "rewritten"} in res["guardrail"]
    assert {"rule": "under5_severance", "action": "corrected"} in res["guardrail"]
    assert res["answer"].startswith("> ⚠️ 정정: 퇴직금은 5인 미만")
