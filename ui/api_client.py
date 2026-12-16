"""ERP 화면 공용 API 클라이언트 (Streamlit 없이 테스트한다).

- 호출은 항상 Streamlit 서버 프로세스에서 httpx로 한다 (브라우저가 API를 직접 부르지 않음 → Origin 헤더 없음).
- 데모일 때만 X-Demo-Session·X-Demo-Client를 붙인다.
- 결과는 ApiResult 하나로 돌려주고, 오류 문구는 화면용 한국어로 정리한다.
- 로그에는 경로·상태 코드만 남긴다 (직원 이름·금액 금지).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=3.0)
LONG_TIMEOUT = httpx.Timeout(60.0, connect=3.0)  # 급여 계산·세무 일정

SESSION_ERROR_PREFIX = "세션 정보가 없습니다"  # app/api_erp.py SESSION_MESSAGE 앞부분
CONNECT_MESSAGE = "API 서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인하고 다시 시도하세요."
CONNECT_MESSAGE_DEMO = "데모 서버가 잠시 쉬고 있을 수 있습니다. 잠시 뒤 새로고침하세요."
TIMEOUT_MESSAGE = "응답이 늦습니다. 잠시 뒤 다시 시도하세요."
NOT_FOUND_MESSAGE = "이미 삭제되었거나 없는 항목입니다."
VALIDATION_MESSAGE = "입력값을 확인하세요."
BUSY_SUFFIX = "잠시 뒤 다시 시도하세요."


@dataclass
class ApiResult:
    """API 호출 결과 하나.

    kind: ok / connect / timeout / http. status: HTTP 코드(연결 실패·시간 초과면 0).
    fields: 422 항목 목록. new_session: 응답에 X-Demo-Session-New: 1이 있었는지.
    """

    ok: bool
    status: int = 0
    data: Any = None
    error: str = ""
    fields: list[dict] = field(default_factory=list)
    new_session: bool = False
    kind: str = "ok"

    @property
    def soft(self) -> bool:
        """빨간 오류가 아니라 '잠시 뒤 다시'로 보여 줄 혼잡·한도 응답인지 (429·503)."""
        return self.status in (429, 503)


def build_headers(demo: bool | None, session_id: str | None, client: str | None) -> dict[str, str]:
    """데모일 때만 세션·방문자 헤더를 만든다. 로컬·알 수 없음(None)이면 빈 사전."""
    if demo is not True:
        return {}
    headers = {}
    if session_id:
        headers["X-Demo-Session"] = session_id
    if client:
        headers["X-Demo-Client"] = client
    return headers


def _json(response: httpx.Response) -> Any:
    if not response.headers.get("content-type", "").startswith("application/json"):
        return None
    try:
        return response.json()
    except ValueError:
        return None


def classify(response: httpx.Response) -> ApiResult:
    """HTTP 응답 → ApiResult. 서버가 준 {"error"} 문구가 있으면 그대로 쓴다."""
    new_session = response.headers.get("X-Demo-Session-New") == "1"
    status = response.status_code
    if status == 204:
        return ApiResult(ok=True, status=status, new_session=new_session)
    body = _json(response)
    if 200 <= status < 300:
        if body is None:
            return ApiResult(False, status, error=f"서버 오류가 났습니다 (HTTP {status}). 다시 시도해 주세요.",
                             new_session=new_session, kind="http")
        return ApiResult(True, status, data=body, new_session=new_session)
    server_error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), str) else ""
    result = ApiResult(False, status, data=body, new_session=new_session, kind="http")
    if status >= 500 and status != 503 or (body is None and status not in (404,)):
        result.error = f"서버 오류가 났습니다 (HTTP {status}). 다시 시도해 주세요."
    elif status == 404:
        result.error = NOT_FOUND_MESSAGE
    elif status == 422:
        result.error = VALIDATION_MESSAGE
        fields = body.get("fields") if isinstance(body, dict) else None
        result.fields = [f for f in fields if isinstance(f, dict)] if isinstance(fields, list) else []
    elif status in (429, 503):
        msg = server_error or "요청이 많습니다."
        # 서버 문구에 이미 '잠시 뒤 다시…'가 있으면 덧붙이지 않는다 (같은 안내가 두 번 나오지 않게)
        result.error = msg if "잠시 뒤" in msg else f"{msg} {BUSY_SUFFIX}"
    else:
        result.error = server_error or f"요청을 처리하지 못했습니다 (HTTP {status})."
    return result


def is_session_error(result: ApiResult) -> bool:
    """데모 세션 헤더 오류(400)인지."""
    return result.status == 400 and result.error.startswith(SESSION_ERROR_PREFIX)


def send(
    client: httpx.Client,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json: Any = None,
    params: dict | None = None,
    timeout: httpx.Timeout | float | None = None,
    demo: bool | None = False,
) -> ApiResult:
    """요청 한 번. 연결 실패·시간 초과도 예외 대신 ApiResult로 돌려준다 (자동 재시도하지 않음)."""
    try:
        response = client.request(
            method, path, headers=headers or None, json=json, params=params, timeout=timeout or DEFAULT_TIMEOUT,
        )
    except httpx.TimeoutException:
        log.warning("API 시간 초과 %s %s", method, path)
        return ApiResult(False, 0, error=TIMEOUT_MESSAGE, kind="timeout")
    except httpx.HTTPError:
        log.warning("API 연결 실패 %s %s", method, path)
        return ApiResult(False, 0, error=CONNECT_MESSAGE_DEMO if demo else CONNECT_MESSAGE, kind="connect")
    result = classify(response)
    if not result.ok:
        log.info("API 오류 %s %s → %s", method, path, result.status)
    return result


def call(
    client: httpx.Client,
    method: str,
    path: str,
    *,
    demo: bool | None,
    session_id: Callable[[], str] | None = None,
    renew_session: Callable[[], str] | None = None,
    visitor: str | None = None,
    json: Any = None,
    params: dict | None = None,
    timeout: httpx.Timeout | float | None = None,
) -> ApiResult:
    """헤더를 붙여 보내고, 데모 세션 오류(400)면 새 세션 id로 딱 한 번만 다시 보낸다."""
    sid = session_id() if session_id else None
    result = send(client, method, path, headers=build_headers(demo, sid, visitor),
                  json=json, params=params, timeout=timeout, demo=demo)
    if demo is True and renew_session is not None and is_session_error(result):
        result = send(client, method, path, headers=build_headers(demo, renew_session(), visitor),
                      json=json, params=params, timeout=timeout, demo=demo)
    return result
