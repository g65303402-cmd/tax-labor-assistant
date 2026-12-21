"""에이전트가 쓸 수 있는 도구 모음. 새 도구는 여기에만 등록하면 된다."""
from __future__ import annotations

from dataclasses import asdict

from app.tools import business_tax, contract, leave, payroll, severance, tax_calendar, withholding

TOOL_FUNCTIONS = {
    **payroll.TOOL_FUNCTIONS,
    "generate_employment_contract": contract.generate_employment_contract,
    "annual_leave_days": leave.annual_leave_days,
    "severance_pay": severance.severance_pay,
    **withholding.TOOL_FUNCTIONS,
    **business_tax.TOOL_FUNCTIONS,
    "tax_calendar": tax_calendar.tax_calendar,
}
TOOL_SCHEMAS = [
    *payroll.TOOL_SCHEMAS, contract.TOOL_SCHEMA, leave.TOOL_SCHEMA, severance.TOOL_SCHEMA,
    withholding.TOOL_SCHEMA, *business_tax.TOOL_SCHEMAS, tax_calendar.TOOL_SCHEMA,
]


# 도구별로 LLM·API가 넘길 수 있는 인자. 스키마에 없는 내부 매개변수(rates 등)는 받지 않는다 (보안 감사 지적).
ALLOWED_ARGS = {s["function"]["name"]: frozenset(s["function"]["parameters"]["properties"]) for s in TOOL_SCHEMAS}


def run_tool(name: str, arguments: dict) -> dict:
    """LLM이 요청한 도구를 실행하고 JSON 직렬화 가능한 dict로 돌려준다. 스키마에 없는 인자는 버린다."""
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        return {"error": f"알 수 없는 도구: {name}"}
    if not isinstance(arguments, dict):
        return {"error": "도구 인자는 객체(JSON object)여야 합니다."}
    allowed = ALLOWED_ARGS.get(name, frozenset())
    arguments = {k: v for k, v in arguments.items() if k in allowed}
    try:
        return asdict(fn(**arguments))
    except (TypeError, ValueError, ArithmeticError) as e:  # ArithmeticError: decimal.InvalidOperation 등 (보안 감사)
        return {"error": f"도구 인자 오류: {e}"}
    except withholding.WageTableError as e:  # 간이세액표 파일이 없거나 형식이 다르면 서버를 죽이지 않고 안내한다
        return {"error": str(e)}
