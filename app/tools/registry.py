"""에이전트가 쓸 수 있는 도구 모음. 새 도구는 여기에만 등록하면 된다."""
from __future__ import annotations

from dataclasses import asdict

from app.tools import contract, leave, payroll, severance

TOOL_FUNCTIONS = {
    **payroll.TOOL_FUNCTIONS,
    "generate_employment_contract": contract.generate_employment_contract,
    "annual_leave_days": leave.annual_leave_days,
    "severance_pay": severance.severance_pay,
}
TOOL_SCHEMAS = [*payroll.TOOL_SCHEMAS, contract.TOOL_SCHEMA, leave.TOOL_SCHEMA, severance.TOOL_SCHEMA]


def run_tool(name: str, arguments: dict) -> dict:
    """LLM이 요청한 도구를 실행하고 JSON 직렬화 가능한 dict로 돌려준다."""
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        return {"error": f"알 수 없는 도구: {name}"}
    try:
        return asdict(fn(**arguments))
    except (TypeError, ValueError) as e:
        return {"error": f"도구 인자 오류: {e}"}
