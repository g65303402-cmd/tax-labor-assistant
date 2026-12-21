"""도구 호출 에이전트 루프.

1) LLM이 질문을 보고 도구(계산/법령검색)를 고른다
2) 도구를 실행해 결과를 다시 LLM에 넣는다
3) LLM은 결과를 근거로 설명만 한다 (숫자는 도구 결과만 사용)
"""
import json
import logging
import time
from collections.abc import Callable
from datetime import date

from app import guardrails
from app.config import settings
from app.llm import chat
from app.observability import observe
from app.rag.retriever import SEARCH_TOOL_SCHEMA, search_law
from app.tools import contract as contract_tool
from app.tools.registry import TOOL_SCHEMAS, run_tool

SYSTEM_PROMPT = """너는 한국 소상공인을 돕는 세무·노무 상담 비서다.

규칙:
- 금액·시간 계산은 절대 직접 하지 말고 반드시 계산 도구를 호출한다.
- 법적 근거가 필요하면 search_law로 검색하고, 답변에 조문(예: 근로기준법 제55조)을 표시한다.
- 상시 근로자 수(5인 미만/이상)에 따라 적용 법이 달라지므로, 모르면 먼저 물어본다.
- 도구 결과에 없는 숫자나 조문을 지어내지 않는다. 도구 결과에 explanation이 있으면 계산 근거는 그 문장을 그대로 쓴다.
- 근로계약서 요청이면 정보가 부족해도 질문하기 전에 먼저 generate_employment_contract를 호출한다.
  지금까지 대화에서 사용자가 말한 값은 모두 넣고, 말하지 않은 값은 지어내지 말고 비워 둔다.
  단, 다른 근로자의 계약서를 새로 요청하면 이전 근로자의 근무 조건(시작일·요일·시간·휴게·임금·업무·계약 기간)은 넣지 않는다.
  사업장 이름·근무 장소·근로자 수만 이어 쓴다. 사용자가 "같은 조건으로"라고 말한 경우에만 이전 조건을 넣는다.
  무엇을 물어볼지는 결과의 missing_fields만 따른다. 그 목록에 없는 항목(계약 유형, 주휴일, 4대보험, 지급 방법)은 묻지 않는다.
  계약서가 만들어지면 본문은 화면에 따로 표시되므로 다시 쓰지 말고, warnings가 있으면 먼저 알려준 뒤
  summary.facts의 문장만 근거로 요점을 설명한다 (facts에 없는 적용 여부나 조문은 말하지 않는다).
- 실수령액·월급 원천세는 net_pay, 4대보험만 물으면 social_insurance를 쓴다. 세율·세액은 도구 결과의 숫자만 쓴다.
- 부가세는 일반·간이과세자 구분과 매출을, 종합소득세는 연 수입과 경비를 모르면 계산 도구를 부르지 말고 먼저 묻는다.
- 신고·납부 기한이나 세금 일정을 물으면 과세 유형을 몰라도 tax_calendar를 부르고, 기한 날짜는 도구 결과에 있는 것만 쓴다.
- 답변 끝에 "정확한 판단은 노무사·세무사 상담을 권장합니다."를 붙인다.
- 한국어로 간결하게 답한다. 한자나 중국어 단어(几, 多少 등)를 섞지 않는다."""

ALL_TOOLS = TOOL_SCHEMAS + [SEARCH_TOOL_SCHEMA]
MAX_STEPS = 5


CONTRACT_TOOL = "generate_employment_contract"
log_ = logging.getLogger(__name__)


def _parse(raw_args: str) -> dict | None:
    try:
        args = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return None
    return args if isinstance(args, dict) else None


@observe(name="tool", as_type="tool")
def _execute(name: str, args: dict) -> dict:
    """도구를 실행한다. 인자 오류와 법령 검색 실패는 예외 대신 {"error": ...}로 돌려줘 LLM이 사용자에게 설명하게 한다.

    계산 도구의 그 밖의 예외는 run_tool이 잡지 않으므로 /chat의 500 처리로 넘어간다.
    """
    if name != "search_law":
        return run_tool(name, args)  # 계산 도구는 run_tool이 인자 오류를 {"error"}로 바꾼다
    query = args.get("query")  # 스키마에 있는 query만 받는다 (top_k 같은 내부 매개변수는 무시)
    if not isinstance(query, str) or not query.strip():
        return {"error": "도구 인자 오류: query(검색할 내용)가 필요합니다."}
    try:
        return search_law(query=query[:500])
    except Exception:  # 색인 없음·임베딩·리랭커 오류 등. 라이브러리 메시지는 기록만 하고 LLM·Langfuse에는 넘기지 않는다
        log_.exception("법령 검색 실패")
        return {"error": "법령 검색에 실패했습니다. 검색 없이 답할 수 없는 내용이면 그렇다고 알려준다."}


# 계약서 입력값 중 사업장 공통 값. 다른 직원 계약서로 넘어가도 이 값만 이어 쓴다.
_EMPLOYER_FIELDS = ("employer_name", "workplace", "employees")
# 0이 올바른 값이 될 수 없는 항목. LLM이 모르는 값을 0으로 채워 보내도 이전 값을 지우지 않는다.
_ZERO_IS_EMPTY = ("wage_amount", "pay_day")
_CONTRACT_FIELDS = frozenset(contract_tool.TOOL_SCHEMA["function"]["parameters"]["properties"])


def _same_person(a: str, b: str) -> bool:
    """공백과 호칭(님·씨)만 다른 이름은 같은 사람으로 본다 (QA 지적: "홍길동님"을 다른 직원으로 보고 조건을 지움)."""
    def norm(name: str) -> str:
        return "".join(str(name).split()).removesuffix("님").removesuffix("씨")

    return norm(a) == norm(b)


def _is_empty(key: str, value: object) -> bool:
    return value in (None, "", []) or (key in _ZERO_IS_EMPTY and value == 0)


def _merge_draft(draft: dict, args: dict) -> dict:
    """계약서 값은 LLM 기억에 맡기지 않는다. 이전 턴까지 모은 값에 이번에 새로 받은 값만 덮어쓴다.

    - 클라이언트가 돌려보낸 draft는 믿지 않고 도구 입력 항목만 남긴다.
    - 근로자 이름이 바뀌면 다른 직원 계약서로 보고, 사업장 공통 값(_EMPLOYER_FIELDS)만 이어 쓴다.
      (이전 직원의 근무 요일·임금이 새 직원 계약서에 그대로 들어가던 문제)
    - 기간의 정함이 없는 계약으로 바꾸면 이전에 받은 종료일을 지운다.
    """
    base = {k: v for k, v in (draft or {}).items() if k in _CONTRACT_FIELDS}
    new = {k: v for k, v in args.items() if k in _CONTRACT_FIELDS and not _is_empty(k, v)}
    old_name, new_name = base.get("employee_name"), new.get("employee_name")
    if old_name and new_name and not _same_person(old_name, new_name):
        base = {k: v for k, v in base.items() if k in _EMPLOYER_FIELDS}
    merged = {**base, **new}
    if new.get("contract_type") == "permanent":
        merged.pop("end_date", None)
    elif "end_date" in new and "contract_type" not in new:
        merged["contract_type"] = "fixed_term"
    return merged


@observe(name="guardrail", as_type="guardrail", capture_input=False)  # 대화 전체를 한 번 더 기록하지 않는다
def _guard(messages: list, answer_text: str) -> tuple[str, list[dict]]:
    """답변의 알려진 오답을 찾아 한 번 다시 쓰게 하고, 그래도 남으면 정정 문구를 붙인다.

    반환: (최종 답변, 개입 기록). 걸린 것이 없으면 답변을 그대로 돌려준다.
    다시 쓰기 호출이 실패하거나 빈 답을 주면 원래 답에 정정 문구를 붙여 돌려준다 (빈 답을 내보내지 않는다).
    """
    if not settings.guardrail_enabled:  # 꺼져 있으면 검사 비용도 들이지 않는다
        return answer_text, []
    violations = guardrails.find_violations(answer_text or "")
    if not violations:
        return answer_text, []
    retry = [
        *messages,
        {"role": "assistant", "content": answer_text},
        {"role": "user", "content": guardrails.rewrite_request(violations)},
    ]
    try:
        rewritten = chat(retry, reasoning_effort=settings.llm_answer_reasoning_effort).choices[0].message.content or ""
    except Exception:  # 다시 쓰기는 보조 단계라 실패해도 이미 받은 답으로 응답한다 (아래에서 로그를 남긴다)
        log_.warning("가드레일 다시 쓰기 호출 실패 → 원래 답에 정정 문구를 붙여 응답", exc_info=True)
        rewritten = ""
    if not rewritten.strip():
        # "다시 썼지만 여전히 틀림"(corrected)과 구분해 기록한다 (보안 감사 지적)
        log = [{"rule": r.id, "action": "corrected_rewrite_failed"} for r in violations]
        return guardrails.prepend_corrections(answer_text, violations), log

    remaining = guardrails.find_violations(rewritten)
    log = [{"rule": r.id, "action": "corrected" if r in remaining else "rewritten"} for r in violations]
    # 다시 쓴 답에 처음과 다른 위반이 새로 생기면 그것도 기록한다
    log += [{"rule": r.id, "action": "corrected"} for r in remaining if r not in violations]
    if remaining:
        rewritten = guardrails.prepend_corrections(rewritten, remaining)
    return rewritten, log


def _finish(answer_text: str, trace: list, documents: list, draft: dict, started: float, guard: list | None = None) -> dict:
    return {
        "answer": answer_text,
        "tool_calls": trace,
        "documents": documents,
        "contract_draft": draft,
        "guardrail": guard or [],  # 출력 검증이 개입했으면 [{"rule": ..., "action": "rewritten"|"corrected"}]
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


EMPLOYEE_HINT = (
    "등록 직원 안내: 이번 질문에 나온 직원은 사장님이 이미 등록해 둔 직원이다. 아래 등록 정보를 도구 인자로 그대로 쓴다. "
    "여기 있는 값은 사용자에게 절대 다시 묻지 말고, 질문에 맞는 계산 도구를 바로 부른다. "
    "예: 실수령액→net_pay, 4대보험→social_insurance, 최저임금 위반 여부→check_minimum_wage, "
    "주휴수당→weekly_holiday_pay, 연차→annual_leave_days, 퇴직금→severance_pay를 바로 부른다."
)


@observe(name="answer")
def answer(
    question: str,
    history: list | None = None,
    contract_draft: dict | None = None,
    tool_defaults: Callable[[str, dict], tuple[dict, list[str]]] | None = None,
    employee_profile: str | None = None,
) -> dict:
    """contract_draft: 이전 응답에서 받은 계약서 입력값. UI가 그대로 돌려보내면 대화가 길어져도 값이 유지된다.

    tool_defaults(도구 이름, 인자) -> (채운 인자, 채운 인자 이름들): 등록 직원 정보로 비어 있는 계산 도구 인자를 채운다.
    /chat이 허용 조건(로컬·Ollama·토글 켬)을 확인한 뒤에만 넘긴다. 계약서 도구에는 쓰지 않는다.
    """
    today = date.today()
    system = (
        f"{SYSTEM_PROMPT}\n\n오늘 날짜: {today:%Y-%m-%d} (올해는 {today.year}년, 내년은 {today.year + 1}년, 작년은 {today.year - 1}년. "
        "\"12월 6일\"처럼 연도 없는 날짜는 오늘 이후 가장 가까운 날로 본다)"
    )
    if tool_defaults is not None:
        # 등록 값은 이 컴퓨터의 LLM에만 준다 (/chat이 로컬·루프백 주소를 확인). LLM이 빠뜨린 인자는 코드가 다시 채운다
        system += f"\n\n{EMPLOYEE_HINT}" + (f"\n등록 정보 (도구 인자 이름: 값)\n{employee_profile}" if employee_profile else "")
    messages = [{"role": "system", "content": system}, *(history or []), {"role": "user", "content": question}]
    trace = []
    documents = []  # 계약서처럼 LLM을 거치지 않고 그대로 보여줄 문서
    draft = dict(contract_draft or {})
    started = time.perf_counter()
    contract_log: list[dict] = []  # 계약서 생성 확인 가드레일 기록
    nudge_step = -1  # 계약서 확인으로 도구를 다시 부르게 한 단계 (-1: 아직 안 함)
    fake_answer = ""  # 다시 부르기 전의 원래 답 (단계가 바닥나면 경고와 함께 돌려준다)

    for step in range(MAX_STEPS):
        # 첫 호출(도구 선택)은 기본 thinking, 도구 결과를 받은 뒤의 호출은 답변용 설정(기본: thinking 끔).
        # 계약서 확인으로 도구를 다시 부르게 한 직후에도 도구 선택이므로 thinking을 켠다.
        effort = None if step in (0, nudge_step + 1) else settings.llm_answer_reasoning_effort
        msg = chat(messages, tools=ALL_TOOLS, reasoning_effort=effort).choices[0].message
        if not msg.tool_calls:
            content = msg.content or ""
            # 계약서가 만들어지지 않았는데 만들었다/요약이라고 답하면, 한 번은 도구를 부르게 하고 그래도 안 되면 경고를 붙인다
            if settings.guardrail_enabled and not documents and guardrails.claims_contract(question, content):
                # 마지막 단계에서 다시 부르면 반복이 끝나 답이 사라지므로, 그때는 바로 경고를 붙인다 (보안 감사 지적)
                if nudge_step < 0 and step < MAX_STEPS - 1:
                    nudge_step = step
                    fake_answer = content
                    contract_log.append({"rule": "fake_contract", "action": "retried"})
                    messages += [
                        {"role": "assistant", "content": content},
                        {"role": "user", "content": guardrails.CONTRACT_NUDGE},
                    ]
                    continue
                contract_log.append({"rule": "fake_contract", "action": "corrected"})
                content = f"{guardrails.CONTRACT_NOT_MADE}\n\n{content}"
            elif contract_log and documents:
                contract_log.append({"rule": "fake_contract", "action": "rewritten"})  # 다시 시도해 실제 문서가 만들어짐
            final, guard = _guard(messages, content)
            return _finish(final, trace, documents, draft, started, contract_log + guard)
        messages.append(msg.model_dump(exclude_none=True))
        for call in msg.tool_calls:
            name, args = call.function.name, _parse(call.function.arguments)
            if args is None:
                result = {"error": "도구 인자가 올바른 JSON이 아닙니다."}
            else:
                dropped_end = ""
                if name == CONTRACT_TOOL:
                    prev_end = draft.get("end_date", "")
                    draft = args = _merge_draft(draft, args)
                    dropped_end = prev_end if prev_end and "end_date" not in draft else ""
                elif tool_defaults is not None:
                    args, _filled = tool_defaults(name, args)
                result = _execute(name, args)
                if dropped_end and isinstance(result.get("warnings"), list):
                    # 병합 단계에서 종료일을 지웠으면 조용히 넘기지 않고 사용자에게 알린다 (QA 지적)
                    result = {**result, "warnings": [
                        f"기간의 정함이 없는 계약으로 바꿔 이전에 받은 종료일({dropped_end})을 지웠습니다. 기간제라면 알려주세요.",
                        *result["warnings"],
                    ]}
            if result.get("contract_markdown"):
                documents.append({"title": "근로계약서", "markdown": result["contract_markdown"]})
                result = {**result, "contract_markdown": "(계약서 본문은 사용자 화면에 따로 표시됨)"}
            elif name == CONTRACT_TOOL and result.get("missing_fields"):
                result = {**result, "note": "계약서는 아직 만들어지지 않았다. missing_fields 항목만 사용자에게 물어본다."}
            trace.append({"tool": name, "arguments": json.dumps(args, ensure_ascii=False) if args else call.function.arguments, "result": result})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, ensure_ascii=False)})

    if fake_answer and not documents:
        # 다시 부른 뒤 단계가 바닥났으면 원래 답과 기록을 버리지 않고 경고를 붙여 돌려준다 (QA 지적)
        contract_log.append({"rule": "fake_contract", "action": "corrected"})
        return _finish(f"{guardrails.CONTRACT_NOT_MADE}\n\n{fake_answer}", trace, documents, draft, started, contract_log)
    return _finish("질문을 처리하지 못했습니다. 조금 더 구체적으로 질문해 주세요.", trace, documents, draft, started)
