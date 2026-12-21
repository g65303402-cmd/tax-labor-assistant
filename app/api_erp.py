"""직원·사업장·급여대장·계약서 API (2단계, docs/specs/2026-12-17-employee-store.md "API").

- 로컬: 127.0.0.1 전용, Host 검사(DNS 리바인딩 방지). 데모: X-Demo-Session 헤더로 세션별 메모리 저장소.
- 오류 본문은 {"error": "..."}. 422는 입력값을 되돌려 주지 않고 필드 이름과 문구만 담는다.
- 로그·오류 문구에 이름·금액을 넣지 않는다. 이 모듈은 LLM·관측 모듈을 불러오지 않는다.
"""
from __future__ import annotations

import logging
import re
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.business_lookup import LookupUnavailable, lookup, normalize_business_number
from app.config import settings
from app.payroll_service import BusinessRuleError, calculate_month, finalize_month, read_month
from app.store import BusinessStore, ConflictError, LimitError, NotFoundError, get_store, get_store_info, now_kst
from app.store.memory_store import DemoBusyError, DemoRateError
from app.store.models import BusinessIn, EmployeeIn, FinalizeIn
from app.tools.contract import generate_employment_contract

log = logging.getLogger(__name__)
router = APIRouter()

_SESSION = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
SESSION_MESSAGE = "세션 정보가 없습니다. 페이지를 새로고침해 주세요."
FREELANCER_CONTRACT_MESSAGE = "프리랜서는 근로계약서 대상이 아닙니다."
_VALUE_ERROR_PREFIX = "Value error, "
# pydantic 기본 오류(영어) → 화면에 보일 한글 문구. ctx 값(한도 등)만 넣고 입력값은 넣지 않는다
_KOREAN_MESSAGES = {
    "greater_than_equal": "{ge} 이상이어야 합니다.",
    "less_than_equal": "{le} 이하여야 합니다.",
    "greater_than": "{gt}보다 커야 합니다.",
    "less_than": "{lt}보다 작아야 합니다.",
    "string_too_long": "{max_length}자 이하로 입력하세요.",
    "string_too_short": "{min_length}자 이상 입력하세요.",
    "too_long": "최대 {max_length}개까지 고를 수 있습니다.",
    "int_type": "정수(원 단위 숫자)로 입력하세요.",
    "int_parsing": "정수(원 단위 숫자)로 입력하세요.",
    "int_from_float": "소수 없이 정수로 입력하세요.",
    "float_type": "숫자로 입력하세요.",
    "float_parsing": "숫자로 입력하세요.",
    "bool_type": "예/아니오 값이어야 합니다.",
    "bool_parsing": "예/아니오 값이어야 합니다.",
    "string_type": "글자로 입력하세요.",
    "list_type": "목록 형태여야 합니다.",
    "literal_error": "허용된 값 중에서 고르세요.",
    "json_invalid": "요청 형식(JSON)이 올바르지 않습니다.",
    "model_attributes_type": "요청 형식이 올바르지 않습니다.",
    "dict_type": "요청 형식이 올바르지 않습니다.",
}


class SessionError(Exception):
    """데모 세션 헤더 오류 (400)."""


def store_dep(
    response: Response,
    x_demo_session: str | None = Header(default=None),
    x_demo_client: str | None = Header(default=None, max_length=100),
) -> BusinessStore:
    """로컬은 SQLite 저장소, 데모는 세션 헤더로 찾은 메모리 저장소. 로컬 모드는 세션 헤더를 무시한다.

    데모에서 세션을 새로 만들었으면 응답 헤더 X-Demo-Session-New: 1 (UI가 "데모 데이터 초기화" 안내에 쓴다).
    X-Demo-Client는 UI가 프록시 헤더에서 읽은 방문자 IP로, 새 세션 수 제한에 쓴다.
    """
    if settings.demo_mode:
        if not x_demo_session or not _SESSION.fullmatch(x_demo_session):
            raise SessionError(SESSION_MESSAGE)
        store, created = get_store_info(x_demo_session, x_demo_client)
        if created:
            response.headers["X-Demo-Session-New"] = "1"
        return store
    return get_store()


Store = Annotated[BusinessStore, Depends(store_dep)]
RowId = Annotated[int, Path(ge=1, le=2**63 - 1)]  # SQLite 정수 범위 밖 id는 500 대신 422


# ---- 사업장 ----
@router.get("/business")
def get_business(store: Store):
    business = store.get_business()
    return {"configured": False} if business is None else {"configured": True, **business}


@router.put("/business")
def put_business(body: BusinessIn, store: Store):
    return {"configured": True, **store.put_business(body.model_dump(), now_kst())}


class BusinessLookupIn(BaseModel):
    """사업자번호 조회 요청. 번호는 저장하지 않는다."""

    model_config = ConfigDict(extra="forbid")
    business_number: str = Field(max_length=20)

    @field_validator("business_number")
    @classmethod
    def _number(cls, v: str) -> str:
        return normalize_business_number(v)


LOOKUP_UNAVAILABLE_MESSAGES = {
    "no_key": "조회 기능이 설정되지 않았습니다. 과세 유형을 직접 선택해 주세요.",
    "network": "국세청 조회에 연결하지 못했습니다. 잠시 뒤 다시 시도하거나 직접 선택해 주세요.",
    "timeout": "국세청 조회에 연결하지 못했습니다. 잠시 뒤 다시 시도하거나 직접 선택해 주세요.",
    "rate_limited": "조회 한도를 넘었습니다. 잠시 뒤 다시 시도하거나 직접 선택해 주세요.",
    "upstream_error": "국세청 조회에 실패했습니다. 직접 선택해 주세요.",
}


@router.post("/business/lookup")
def lookup_business(body: BusinessLookupIn):
    """사업자번호로 과세 유형·휴폐업 상태를 조회한다 (저장소를 쓰지 않고, 저장하지 않는다)."""
    return lookup(body.business_number).to_dict()


async def lookup_unavailable_handler(_request: Request, exc: LookupUnavailable) -> JSONResponse:
    return JSONResponse(status_code=503, content={
        "error": LOOKUP_UNAVAILABLE_MESSAGES.get(exc.reason, LOOKUP_UNAVAILABLE_MESSAGES["upstream_error"]),
        "reason": exc.reason})


# ---- 직원 ----
@router.post("/employees", status_code=201)
def add_employee(body: EmployeeIn, store: Store):
    employee = store.add_employee(body.model_dump(), now_kst())
    log.info("직원 등록 id=%s", employee["id"])
    return employee


@router.get("/employees")
def list_employees(store: Store):
    employees = store.list_employees()
    return {"employees": employees, "count": len(employees)}


@router.get("/employees/{employee_id}")
def get_employee(employee_id: RowId, store: Store):
    return store.get_employee(employee_id)


@router.put("/employees/{employee_id}")
def update_employee(employee_id: RowId, body: EmployeeIn, store: Store):
    employee = store.update_employee(employee_id, body.model_dump(), now_kst())
    log.info("직원 수정 id=%s", employee_id)
    return employee


@router.delete("/employees/{employee_id}", status_code=204)
def delete_employee(employee_id: RowId, store: Store, force: bool = False):
    store.delete_employee(employee_id, force=force)
    log.info("직원 삭제 id=%s force=%s", employee_id, force)
    return Response(status_code=204)


# ---- 급여대장 ----
@router.post("/payroll/{year_month}/calculate")
def calculate(year_month: str, store: Store):
    return calculate_month(store, year_month)


@router.post("/payroll/{year_month}/finalize")
def finalize(year_month: str, body: FinalizeIn, store: Store):
    return finalize_month(store, year_month)


@router.get("/payroll/{year_month}")
def get_payroll(year_month: str, store: Store):
    return read_month(store, year_month)


# ---- 계약서 ----
def contract_args(employee: dict, business: dict | None) -> dict:
    """저장된 직원·사업장 값 → generate_employment_contract 인자 (명세의 대응표 그대로)."""
    business = business or {}
    return {
        "employer_name": business.get("name") or "",
        "employee_name": employee["name"],
        "start_date": employee["hire_date"],
        "workplace": employee["workplace"] or business.get("address") or "",
        "job_description": employee["job_description"] or "",
        "work_days": list(employee["work_days"]) or None,
        "start_time": employee["start_time"] or "",
        "end_time": employee["end_time"] or "",
        "break_minutes": employee["break_minutes"],
        "wage_type": employee["wage_type"],
        "wage_amount": employee["wage_amount"],
        "pay_day": employee["pay_day"] or 0,
        "employees": business.get("employee_count"),
        "contract_type": employee["contract_type"],
        "end_date": employee["end_date"] or "",
        "weekly_holiday": employee["weekly_holiday"] or "",
        "pay_method": employee["pay_method"],
        "social_insurance": employee["social_insurance"],
    }


@router.post("/employees/{employee_id}/contracts")
def create_contract(employee_id: RowId, store: Store):
    employee = store.get_employee(employee_id)
    if employee["employment_type"] == "freelancer":
        raise BusinessRuleError(FREELANCER_CONTRACT_MESSAGE)
    args = contract_args(employee, store.get_business())
    try:
        result = generate_employment_contract(**args)
    except (ValueError, TypeError) as e:
        log.error("계약서 생성 입력 오류 id=%s: %s", employee_id, type(e).__name__)
        return JSONResponse(status_code=422, content={"error": "계약서 입력값이 올바르지 않습니다. 직원 정보를 확인하세요.", "fields": []})
    if not result.ready:
        return {"saved": False, "missing_fields": result.missing_fields, "warnings": result.warnings}
    saved = store.add_contract(employee_id, args, result.summary, result.contract_markdown, now_kst())
    log.info("계약서 저장 id=%s employee_id=%s", saved["id"], employee_id)
    return JSONResponse(status_code=201, content={
        "saved": True, "contract_id": saved["id"], "employee_id": employee_id, "created_at": saved["created_at"],
        "summary": result.summary, "warnings": result.warnings, "contract_markdown": result.contract_markdown,
        "legal_basis": result.legal_basis,
    })


@router.get("/contracts")
def list_contracts(store: Store, employee_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None):
    names = {e["id"]: e["name"] for e in store.list_employees()}
    contracts = [{**c, "employee_name": names.get(c["employee_id"])} for c in store.list_contracts(employee_id)]
    return {"contracts": contracts, "count": len(contracts)}


@router.get("/contracts/{contract_id}")
def get_contract(contract_id: RowId, store: Store):
    return store.get_contract(contract_id)


@router.delete("/contracts/{contract_id}", status_code=204)
def delete_contract(contract_id: RowId, store: Store):
    store.delete_contract(contract_id)
    return Response(status_code=204)


# ---- 오류 처리·Host 검사 ----
def _error(status: int):
    async def handler(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=status, content={"error": str(exc)})
    return handler


def _field_message(err: dict) -> str:
    if err.get("type") == "extra_forbidden":
        return "저장하지 않는 항목입니다."
    if err.get("type") == "missing":
        return "필수 항목입니다."
    ctx = err.get("ctx") or {}
    typ = err.get("type", "")
    if typ in _KOREAN_MESSAGES:
        return _KOREAN_MESSAGES[typ].format(**{k: _num(v) for k, v in ctx.items()})
    msg = str(err.get("msg", ""))
    return msg.removeprefix(_VALUE_ERROR_PREFIX)


def _num(value: object) -> object:
    """한도 숫자를 1,000 단위 쉼표로 (100000000 → 100,000,000)."""
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else value


async def validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI 기본 422는 input에 요청 값(이름 등)을 되돌려 준다. 필드 이름과 문구만 남긴다."""
    fields = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path", "header")]
        # 보낸 쪽이 지어낸 키 이름은 되돌려 주지 않는다 (키에 개인정보를 넣는 경우)
        field = "(알 수 없는 항목)" if err.get("type") == "extra_forbidden" else ".".join(loc) or "body"
        fields.append({"field": field, "message": _field_message(err)})
    return JSONResponse(status_code=422, content={"error": "입력값이 올바르지 않습니다.", "fields": fields})


_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _origin_allowed(origin: str) -> bool:
    """브라우저가 붙인 Origin이 이 앱(127.0.0.1·localhost)인지. 'null'·다른 사이트는 거절."""
    host = urlsplit(origin).hostname if origin and origin != "null" else None
    return host is not None and host.lower() in {h.lower() for h in settings.allowed_hosts}


def _host_allowed(host_header: str) -> bool:
    host = host_header.strip().lower()
    if host.startswith("["):  # IPv6 [::1]:8000
        host = host.split("]")[0] + "]"
    else:
        host = host.split(":")[0]
    return host in {h.lower() for h in settings.allowed_hosts}


def install(app: FastAPI) -> None:
    """라우터·오류 처리기·Host 검사를 앱에 붙인다."""
    app.include_router(router)
    app.add_exception_handler(NotFoundError, _error(404))
    app.add_exception_handler(ConflictError, _error(409))
    app.add_exception_handler(LimitError, _error(400))
    app.add_exception_handler(BusinessRuleError, _error(400))
    app.add_exception_handler(SessionError, _error(400))
    app.add_exception_handler(DemoBusyError, _error(503))
    app.add_exception_handler(DemoRateError, _error(429))
    app.add_exception_handler(LookupUnavailable, lookup_unavailable_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)

    @app.middleware("http")
    async def check_host(request: Request, call_next):
        # 로컬 모드만: 다른 웹페이지가 DNS 리바인딩으로 127.0.0.1 API를 부르는 것을 막는다 (데모는 Modal 도메인이라 제외)
        if not settings.demo_mode:
            if not _host_allowed(request.headers.get("host", "")):
                return JSONResponse(status_code=400, content={"error": "허용되지 않은 호스트입니다."})
            # CSRF: 다른 웹페이지가 http://127.0.0.1:8000 으로 보내는 변경 요청을 막는다 (UI는 서버에서 호출해 Origin이 없다)
            origin = request.headers.get("origin")
            if request.method not in _SAFE_METHODS and origin is not None and not _origin_allowed(origin):
                return JSONResponse(status_code=403, content={"error": "다른 사이트에서 보낸 요청은 처리하지 않습니다."})
        return await call_next(request)
