"""Streamlit 세션과 API 호출을 잇는 얇은 층.

- 데모 세션 id: Streamlit 서버가 만들어 서버 메모리(st.session_state)에만 둔다. 브라우저 새로고침이면 새 세션.
- 데모 여부: /health?deep=false의 demo_mode (60초 캐시). 실패하면 None(알 수 없음) → 헤더를 붙이지 않는다.
- 데모 데이터 초기화 감지: 첫 호출 뒤에 다시 X-Demo-Session-New: 1이 오면 한 번 안내한다.
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Any

import httpx
import streamlit as st

from ui import api_client
from ui.api_client import ApiResult
from ui.view_helpers import client_from_headers

API_URL = os.getenv("API_URL", "http://localhost:8000")
RESET_NOTICE = (
    "데모 데이터가 초기화되었습니다. 데모는 일정 시간(약 1시간) 쓰지 않으면, "
    "또는 서버가 재시작되면 처음 상태로 돌아갑니다."
)


@st.cache_resource
def http_client() -> httpx.Client:
    """프로세스 전체가 함께 쓰는 httpx 클라이언트 (연결 재사용)."""
    return httpx.Client(base_url=API_URL, timeout=api_client.DEFAULT_TIMEOUT)


@st.cache_data(ttl=60, show_spinner=False)
def _health() -> dict | None:
    try:
        r = httpx.get(f"{API_URL}/health", params={"deep": "false"}, timeout=5)
        data = r.json()
        return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def health() -> dict | None:
    """서버 설정(/health?deep=false). 연결하지 못하면 None — 캐시하지 않고 다음 실행에 다시 묻는다."""
    data = _health()
    if data is None:
        _health.clear()
    return data


def is_demo() -> bool | None:
    """공개 데모면 True, 로컬이면 False, 서버를 몰라 판단할 수 없으면 None."""
    data = health()
    return None if data is None else bool(data.get("demo_mode"))


def session_id() -> str:
    """이 브라우저 탭의 데모 세션 id (uuid4 hex 32자)."""
    return st.session_state.setdefault("demo_session", uuid.uuid4().hex)


def renew_session_id() -> str:
    """세션 오류(400) 때 새 id를 발급한다."""
    st.session_state["demo_session"] = uuid.uuid4().hex
    st.session_state.pop("demo_session_started", None)
    return st.session_state["demo_session"]


def api(method: str, path: str, *, json: Any = None, params: dict | None = None, long: bool = False) -> ApiResult:
    """ERP API 호출. 데모면 세션·방문자 헤더를 붙이고, 초기화되었으면 안내를 띄운다."""
    demo = is_demo()
    result = api_client.call(
        http_client(), method, path, demo=demo, session_id=session_id, renew_session=renew_session_id,
        visitor=client_from_headers(st.context.headers), json=json, params=params,
        timeout=api_client.LONG_TIMEOUT if long else None,
    )
    if demo is True:
        if result.new_session and st.session_state.get("demo_session_started"):
            st.warning(RESET_NOTICE, icon=":material/restart_alt:")
        if result.ok or result.new_session:
            st.session_state["demo_session_started"] = True
    return result


# ---------- 요청 중 잠금 (더블클릭·연타 방지) ----------
# 저장·삭제·계산·확정·만들기 버튼은 on_click=start_action으로 '할 일'만 적고, 화면을 그린 뒤 take_action으로 꺼내 실행한다.
# 버튼은 disabled=is_busy()로 그려지므로 요청이 도는 동안 비활성으로 보인다. 실행이 끝나면 finish_action 후 st.rerun.
# 비활성이 브라우저에 닿기 전에 들어온 두 번째 클릭은 (1) 잠금 중이면 무시, (2) 같은 동작이 방금(DEBOUNCE_S) 끝났으면 무시한다.
BUSY_KEY = "busy"
BUSY_LAST_KEY = "busy_last"
DEBOUNCE_S = 1.5
BUSY_STALE_S = 120.0  # 이보다 오래된 잠금은 남은 찌꺼기로 보고 푼다 (프로세스 이상 종료 대비)


def is_busy() -> bool:
    """요청이 진행 중인지 (버튼 disabled 값)."""
    state = st.session_state.get(BUSY_KEY)
    if not state:
        return False
    if time.monotonic() - state.get("started", 0) > BUSY_STALE_S:
        st.session_state.pop(BUSY_KEY, None)
        return False
    return True


def start_action(action: str, payload: dict | None = None) -> None:
    """버튼 on_click 콜백: 잠금이 없을 때만 할 일을 적는다."""
    if is_busy():
        return
    last = st.session_state.get(BUSY_LAST_KEY)
    if last and last[0] == action and time.monotonic() - last[1] < DEBOUNCE_S:
        return
    st.session_state[BUSY_KEY] = {"action": action, "payload": payload or {}, "started": time.monotonic()}


def pending_action(action: str) -> dict | None:
    """이 동작이 실행을 기다리고 있으면 payload, 아니면 None (꺼내지 않는다)."""
    state = st.session_state.get(BUSY_KEY)
    if state and state.get("action") == action and not state.get("running"):
        return state.get("payload") or {}
    return None


def take_action(action: str) -> dict | None:
    """기다리는 동작을 '실행 중'으로 바꾸고 payload를 돌려준다. 같은 실행에서 두 번 돌지 않는다."""
    payload = pending_action(action)
    if payload is not None:
        st.session_state[BUSY_KEY]["running"] = True
    return payload


def finish_action() -> None:
    """잠금을 푼다. try/finally에서 불러 중간에 끊겨도 잠금이 남지 않게 한다."""
    state = st.session_state.pop(BUSY_KEY, None)
    if state:
        st.session_state[BUSY_LAST_KEY] = (state.get("action"), time.monotonic())


def cancel_action() -> None:
    """실행하지 않고 잠금만 푼다 (예: 대화상자가 닫혀 할 일이 사라진 경우)."""
    st.session_state.pop(BUSY_KEY, None)


def release_other_actions(prefix: str) -> None:
    """다른 페이지의 동작이 실행되지 못하고 남아 있으면 지운다 (예: 클릭 직후 메뉴를 옮긴 경우).

    각 페이지가 맨 앞에서 자기 동작 이름의 접두어(예: 'payroll-')로 부른다. 실행 중인 동작은 건드리지 않는다.
    """
    state = st.session_state.get(BUSY_KEY)
    if state and not state.get("running") and not str(state.get("action", "")).startswith(prefix):
        st.session_state.pop(BUSY_KEY, None)
